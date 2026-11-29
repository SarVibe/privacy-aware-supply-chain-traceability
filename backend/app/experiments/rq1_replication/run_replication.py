"""Run the full dataset-B RQ1 replication over fixed noisy data and splits."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Iterable

import pandas as pd

from experiments.rq1_replication.dataset import _guard_output
from src.common.config import Config, load_config
from src.common.data.splitting import apply_split
from src.common.evaluation.metrics import evaluate_clusters
from src.common.experiment.io import write_csv
from src.common.experiment_metadata import write_metadata
from src.common.linking.bloom import BloomLinker
from src.common.linking.exact import ExactLinker
from src.common.linking.threshold import select_single_tau, threshold_values, tune_tau
from src.common.paths import app_dir, prepared_dir

SPLITS = ((0.50, "50_50"), (0.30, "30_70"))
NOISE_LEVELS = (0.0, 0.05, 0.15, 0.30, 0.40)
METHODS = ("raw_exact", "normalized_exact", "bloom_fuzzy")


def _split_file(seed: int, label: str, cfg: Config) -> Path:
    return app_dir() / cfg.paths.splits / f"split_seed{seed}_{label}.json"


def _read_noisy(seed: int, level: float, cfg: Config, base: pd.DataFrame) -> pd.DataFrame:
    if level == 0:
        return base
    return pd.read_csv(
        app_dir() / f"data/generated_replication/noisy/seed{seed}/noise_{round(level * 100):02d}.csv",
        dtype=str, keep_default_na=False,
    )


def _pair_counts(truth: pd.Series, labels: pd.Series, pairs: set[tuple[str, str]]) -> tuple[int, int]:
    """Count all false-positive record links and those from selected entity pairs."""
    total_fp = 0
    lookalike_fp = 0
    groups = labels.groupby(labels, sort=False).groups
    for record_ids in groups.values():
        entity_counts = truth.loc[list(record_ids)].value_counts().to_dict()
        size = sum(map(int, entity_counts.values()))
        total_fp += size * (size - 1) // 2 - sum(int(n) * (int(n) - 1) // 2 for n in entity_counts.values())
        for entity_a, entity_b in pairs:
            lookalike_fp += int(entity_counts.get(entity_a, 0)) * int(entity_counts.get(entity_b, 0))
    return total_fp, lookalike_fp


def _attribution(
    truth: pd.Series, labels: pd.Series, pair92: set[tuple[str, str]], pair98: set[tuple[str, str]]
) -> dict[str, float | int]:
    """Calculate descriptive false-positive shares linked to clean look-alikes."""
    total, attributed92 = _pair_counts(truth, labels, pair92)
    _, attributed98 = _pair_counts(truth, labels, pair98)
    return {
        "false_positive_record_links": total,
        "lookalike_fp_links_dice_ge_0_92": attributed92,
        "share_fp_links_dice_ge_0_92": attributed92 / total if total else float("nan"),
        "lookalike_fp_links_dice_ge_0_98": attributed98,
        "share_fp_links_dice_ge_0_98": attributed98 / total if total else float("nan"),
    }


def execute(
    cfg: Config,
    *,
    seeds: Iterable[int] | None = None,
    split_specs: tuple[tuple[float, str], ...] = SPLITS,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Tune each cutoff on validation only and evaluate all configured test cells."""
    chosen_seeds = tuple(cfg.seeds if seeds is None else seeds)
    if not chosen_seeds or len(set(chosen_seeds)) != len(chosen_seeds) or not set(chosen_seeds) <= set(cfg.seeds):
        raise ValueError("Seeds must be unique configured replication seeds")
    if tuple(cfg.noise_levels) != NOISE_LEVELS:
        raise ValueError("Replication noise levels differ from the pre-specified set")
    base = pd.read_csv(prepared_dir(cfg) / "base_dataset.csv", dtype=str, keep_default_na=False)
    rid, eid = cfg.columns.record_id, cfg.columns.entity_id
    profile_path = app_dir() / "results/rq1_replication/lookalikes_cluster_composite.csv"
    lookalikes = pd.read_csv(profile_path)
    pair92 = {tuple(sorted((row.entity_a, row.entity_b))) for row in lookalikes.itertuples() if row.dice >= 0.92}
    pair98 = {tuple(sorted((row.entity_a, row.entity_b))) for row in lookalikes.itertuples() if row.dice >= 0.98}
    grid = threshold_values(cfg.tau_grid)

    raw_rows: list[dict[str, object]] = []
    tau_rows: list[dict[str, object]] = []
    validation_rows: list[dict[str, object]] = []
    attribution_rows: list[dict[str, object]] = []
    for seed in chosen_seeds:
        noisy_frames = {level: _read_noisy(seed, level, cfg, base) for level in NOISE_LEVELS}
        for val_fraction, split_label in split_specs:
            split_path = _split_file(seed, split_label, cfg)
            if not split_path.is_file():
                raise FileNotFoundError(split_path)
            split = json.loads(split_path.read_text(encoding="utf-8"))
            val_frames: dict[float, pd.DataFrame] = {}
            test_frames: dict[float, pd.DataFrame] = {}
            for level, frame in noisy_frames.items():
                validation, test = apply_split(frame, split, cfg)
                if set(validation[eid]).intersection(test[eid]):
                    raise AssertionError("Entity overlap in validation/test")
                val_frames[level], test_frames[level] = validation, test

            policies: dict[str, float] = {}
            for field_set in cfg.field_sets:
                if any(eid in frame.drop(columns=eid).columns for frame in val_frames.values()):
                    raise AssertionError("entity_id reached validation linker inputs")
                table = tune_tau(val_frames, grid, {"cfg": cfg, "field_set": field_set})
                tau = select_single_tau(table)
                policies[field_set] = tau
                for row in table.to_dict("records"):
                    validation_rows.append({
                        "seed": seed, "split": split_label, "val_fraction": val_fraction,
                        "field_set": field_set, **row, "selected": bool(row["tau"] == tau),
                    })
                tau_rows.append({
                    "seed": seed, "split": split_label, "val_fraction": val_fraction,
                    "field_set": field_set, "selected_tau": tau,
                    "validation_mean_f1_at_selected_tau": float(table.loc[table.tau.eq(tau), "f1"].mean()),
                    "grid_boundary": bool(tau in (grid[0], grid[-1])),
                })

            for level, test in test_frames.items():
                truth = test.set_index(rid)[eid]
                features = test.drop(columns=eid)
                if eid in features.columns:
                    raise AssertionError("entity_id reached test linker inputs")
                for field_set in cfg.field_sets:
                    methods = (
                        ExactLinker("raw_exact", field_set, False, cfg),
                        ExactLinker("normalized_exact", field_set, True, cfg),
                        BloomLinker("bloom_fuzzy", field_set, policies[field_set], cfg),
                    )
                    for linker in methods:
                        start = time.perf_counter()
                        labels = linker.link(features)
                        elapsed = time.perf_counter() - start
                        metrics = evaluate_clusters(truth, labels)
                        raw_rows.append({
                            "run_id": f"seed{seed}_{split_label}_n{round(level * 100):02d}_{field_set}_{linker.name}",
                            "seed": seed, "split": split_label, "val_fraction": val_fraction,
                            "noise_level": level, "method": linker.name, "field_set": field_set,
                            "tau": policies[field_set] if linker.name == "bloom_fuzzy" else None,
                            "tau_mode": "single" if linker.name == "bloom_fuzzy" else "none",
                            **metrics, "runtime_sec": elapsed,
                        })
                        if linker.name == "bloom_fuzzy":
                            attribution_rows.append({
                                "seed": seed, "split": split_label, "val_fraction": val_fraction,
                                "noise_level": level, "field_set": field_set,
                                "selected_tau": policies[field_set],
                                **_attribution(truth, labels, pair92, pair98),
                            })
    return (
        pd.DataFrame(raw_rows), pd.DataFrame(tau_rows),
        pd.DataFrame(validation_rows), pd.DataFrame(attribution_rows),
    )


def main(argv: list[str] | None = None) -> None:
    """Run and save the full ten-seed, two-split replication."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    cfg = load_config("rq1_replication")
    raw, taus, validation, attribution = execute(cfg)
    root = (app_dir() / "results/rq1_replication").resolve()
    root.mkdir(parents=True, exist_ok=True)
    for filename, frame in (
        ("raw_runs.csv", raw), ("tau_selection.csv", taus),
        ("tau_validation.csv", validation), ("false_positive_attribution.csv", attribution),
    ):
        write_csv(frame, _guard_output(root / filename, root))
    write_metadata(
        _guard_output(root / "metadata.json", root), cfg, cfg.seeds,
        extra={
            "dataset": "product.txt replication",
            "sample_entities": 306,
            "sample_records": 1626,
            "split_scenarios": {label: fraction for fraction, label in SPLITS},
            "noise_levels": list(NOISE_LEVELS),
            "tau_policy": "one per seed, split, and field set selected from validation mean F1 across all five noise levels",
            "primary_comparison": "composite fuzzy versus normalized exact, 50/50 split",
        },
    )
    print(f"Saved {len(raw)} test runs, {len(taus)} selected tau values, and {len(attribution)} attribution rows.")


if __name__ == "__main__":
    main()
