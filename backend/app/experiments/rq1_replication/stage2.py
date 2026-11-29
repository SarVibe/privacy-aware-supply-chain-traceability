"""Generate replication noise and splits, then run the seed-0 primary cell."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from experiments.rq1_replication.dataset import _guard_output
from src.common.config import Config, load_config
from src.common.data.splitting import apply_split, save_split, split_entities
from src.common.evaluation.metrics import evaluate_clusters
from src.common.experiment.io import write_csv
from src.common.linking.exact import ExactLinker
from src.common.linking.bloom import BloomLinker
from src.common.linking.threshold import threshold_values, tune_tau, select_single_tau
from src.common.noise.typo_noise import inject_noise
from src.common.paths import app_dir, prepared_dir, splits_dir
from src.common.seeding import make_rng

SPLIT_SPECS = ((0.50, "50_50"), (0.30, "30_70"))


def _split_path(seed: int, label: str, cfg: Config) -> Path:
    return splits_dir(cfg) / f"split_seed{seed}_{label}.json"


def prepare_splits_and_noise(cfg: Config) -> pd.DataFrame:
    """Persist all planned entity splits and noisy copies, with invariants checked."""
    base = pd.read_csv(prepared_dir(cfg) / "base_dataset.csv", dtype=str, keep_default_na=False)
    rid, eid = cfg.columns.record_id, cfg.columns.entity_id
    generated_root = (app_dir() / "data/generated_replication").resolve()
    splits_dir(cfg, create=True)
    audit: list[dict[str, object]] = []

    for seed in cfg.seeds:
        for fraction, label in SPLIT_SPECS:
            split = split_entities(base[eid], fraction, make_rng(seed, "split"))
            validation, test = apply_split(base, split, cfg)
            overlap = set(validation[eid]).intersection(test[eid])
            if overlap:
                raise AssertionError(f"Seed {seed} {label} split has entity overlap")
            if set(validation[eid]) | set(test[eid]) != set(base[eid]):
                raise AssertionError(f"Seed {seed} {label} split does not cover all entities")
            path = _guard_output(_split_path(seed, label, cfg), generated_root)
            save_split(split, path)
            audit.append({
                "seed": seed, "split": label, "validation_entities": validation[eid].nunique(),
                "test_entities": test[eid].nunique(), "validation_records": len(validation),
                "test_records": len(test), "entity_overlap": len(overlap),
            })

    noisy_root = (app_dir() / "data/generated_replication/noisy").resolve()
    noise_rows: list[dict[str, object]] = []
    for seed in cfg.seeds:
        for level in cfg.noise_levels:
            if level == 0:
                continue
            noisy, log = inject_noise(
                base, level, cfg.noise_fields, cfg.typos_per_selected_record,
                make_rng(seed, f"noise_{level}"), record_id_column=rid, entity_id_column=eid,
            )
            selected_expected = round(level * len(base))
            selected_actual = int(log[rid].nunique())
            changed = int(log.loc[log.n_typos.gt(0), rid].nunique())
            if selected_actual != selected_expected or changed != selected_expected:
                raise AssertionError(f"Seed {seed} {level:.0%}: selected/changed records mismatch")
            if not log.n_typos.between(1, 2).all() or log.skipped_reason.ne("").any():
                raise AssertionError(f"Seed {seed} {level:.0%}: one or more selected descriptions were not mutated")
            before = base.set_index(rid)
            after = noisy.set_index(rid)
            if not before[eid].equals(after[eid]):
                raise AssertionError("Noise modified entity_id")
            structured = [c for c in base.columns if c not in (rid, cfg.columns.description)]
            if not before[structured].equals(after[structured]):
                raise AssertionError("Noise modified a field other than description")
            if not before[cfg.columns.description].map(_digits).equals(after[cfg.columns.description].map(_digits)):
                raise AssertionError("Noise modified digit characters")

            level_label = round(level * 100)
            out_dir = noisy_root / f"seed{seed}"
            noisy_path = _guard_output(out_dir / f"noise_{level_label:02d}.csv", generated_root)
            log_path = _guard_output(out_dir / f"noise_{level_label:02d}_log.csv", generated_root)
            out_dir.mkdir(parents=True, exist_ok=True)
            noisy.to_csv(noisy_path, index=False)
            log.to_csv(log_path, index=False)
            noise_rows.append({
                "seed": seed, "noise_level": level, "expected_selected": selected_expected,
                "selected": selected_actual, "changed": changed,
                "mean_typos_per_selected": float(log.n_typos.mean()),
                "digit_sequences_unchanged": True,
            })

    audit_root = (app_dir() / "results/rq1_replication").resolve()
    split_audit = pd.DataFrame(audit)
    noise_audit = pd.DataFrame(noise_rows)
    write_csv(split_audit, _guard_output(audit_root / "split_audit.csv", audit_root))
    write_csv(noise_audit, _guard_output(audit_root / "noise_audit.csv", audit_root))
    return noise_audit


def _digits(text: str) -> str:
    """Return digit characters in order for the protected-digit audit."""
    return "".join(character for character in text if character.isdigit())


def run_seed0_primary(cfg: Config) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Tune on seed-0 validation only and score seed-0 50/50 test only."""
    base = pd.read_csv(prepared_dir(cfg) / "base_dataset.csv", dtype=str, keep_default_na=False)
    rid, eid = cfg.columns.record_id, cfg.columns.entity_id
    split = json.loads(_split_path(0, "50_50", cfg).read_text(encoding="utf-8"))
    noisy_frames: dict[float, pd.DataFrame] = {0.0: base}
    for level in cfg.noise_levels:
        if level:
            path = app_dir() / f"data/generated_replication/noisy/seed0/noise_{round(level * 100):02d}.csv"
            noisy_frames[level] = pd.read_csv(path, dtype=str, keep_default_na=False)
    val_frames: dict[float, pd.DataFrame] = {}
    test_frames: dict[float, pd.DataFrame] = {}
    for level, frame in noisy_frames.items():
        validation, test = apply_split(frame, split, cfg)
        if set(validation[eid]).intersection(test[eid]):
            raise AssertionError("Seed-0 primary split has entity overlap")
        val_frames[level] = validation
        test_frames[level] = test

    grid = threshold_values(cfg.tau_grid)
    raw_rows: list[dict[str, object]] = []
    tau_rows: list[dict[str, object]] = []
    for field_set in cfg.field_sets:
        for validation in val_frames.values():
            validation_features = validation.drop(columns=eid)
            if eid in validation_features.columns:
                raise AssertionError("entity_id reached a validation linker input")
        validation_table = tune_tau(val_frames, grid, {"cfg": cfg, "field_set": field_set})
        for row in validation_table.to_dict("records"):
            tau_rows.append({"seed": 0, "field_set": field_set, **row})
        tau = select_single_tau(validation_table)
        for level, test in test_frames.items():
            truth = test.set_index(rid)[eid]
            features = test.drop(columns=eid)
            if eid in features.columns:
                raise AssertionError("entity_id reached a test linker input")
            methods = (
                ExactLinker("raw_exact", field_set, False, cfg),
                ExactLinker("normalized_exact", field_set, True, cfg),
                BloomLinker("bloom_fuzzy", field_set, tau, cfg),
            )
            for linker in methods:
                labels = linker.link(features)
                raw_rows.append({
                    "seed": 0, "split": "50/50", "noise_level": level,
                    "method": linker.name, "field_set": field_set,
                    "tau": tau if linker.name == "bloom_fuzzy" else None,
                    **evaluate_clusters(truth, labels),
                })
    raw = pd.DataFrame(raw_rows)
    tuning = pd.DataFrame(tau_rows)
    expected = {0.05: 0.9025, 0.15: 0.7225, 0.30: 0.49, 0.40: 0.36}
    sanity = raw.loc[(raw.field_set == "composite") & (raw.method == "normalized_exact")].copy()
    sanity["expected_recall"] = sanity.noise_level.map(expected)
    sanity["recall_deviation"] = sanity.recall - sanity.expected_recall
    sanity["flag_gt_0_05"] = sanity.recall_deviation.abs().gt(0.05)
    return raw, tuning, sanity


def main(argv: list[str] | None = None) -> None:
    """Run Stage 2 data generation and the single seed-0 primary experiment."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    cfg = load_config("rq1_replication")
    noise_audit = prepare_splits_and_noise(cfg)
    raw, tuning, sanity = run_seed0_primary(cfg)
    results_root = (app_dir() / "results/rq1_replication").resolve()
    for name, frame in (("seed0_primary_runs.csv", raw), ("seed0_validation_tau.csv", tuning),
                        ("seed0_recall_sanity.csv", sanity)):
        destination = _guard_output(results_root / name, results_root)
        write_csv(frame, destination)
    print("Noise audit:")
    print(noise_audit.to_string(index=False))
    print("\nSeed-0 primary test results:")
    print(raw.to_string(index=False))
    print("\nNormalized-exact composite recall sanity:")
    print(sanity[["noise_level", "recall", "expected_recall", "recall_deviation", "flag_gt_0_05"]].to_string(index=False))
    print("\nLinker input entity_id check: PASS (dropped before tuning and linking).")


if __name__ == "__main__":
    main()
