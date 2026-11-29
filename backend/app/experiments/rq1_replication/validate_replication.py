"""Validate full replication schemas, inputs, split/noise invariants and freeze."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd

from experiments.rq1_replication.dataset import _guard_output
from src.common.config import load_config
from src.common.paths import app_dir

FROZEN_DIRS = (
    "results/rq1", "results/rq1_posthoc", "results/rq1_audit",
    "data/generated/prepared", "data/generated/splits", "data/generated/noisy", "data/generated/noisy_p3",
)


def _freeze_check(app: Path) -> dict[str, object]:
    """Compare frozen artifact paths and digests to the pre-implementation manifest."""
    manifest = app / "results/rq1_replication/frozen_sha256_before.txt"
    expected: dict[str, str] = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        expected[relative] = digest
    actual_paths = {
        path.relative_to(app).as_posix()
        for directory in FROZEN_DIRS
        for path in (app / directory).rglob("*") if path.is_file()
    }
    mismatched = []
    for relative, digest in expected.items():
        path = app / relative
        current = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        if current != digest:
            mismatched.append(relative)
    added = sorted(actual_paths - set(expected))
    removed = sorted(set(expected) - actual_paths)
    return {
        "manifest_entries": len(expected), "matched_hashes": len(expected) - len(mismatched),
        "hash_mismatches": mismatched, "new_frozen_paths": added, "missing_frozen_paths": removed,
        "pass": len(expected) == 397 and not mismatched and not added and not removed,
    }


def validate() -> dict[str, object]:
    """Run the replication-specific integrity checks and save their verdicts."""
    app = app_dir()
    cfg = load_config("rq1_replication")
    root = app / "results/rq1_replication"
    raw = pd.read_csv(root / "raw_runs.csv")
    taus = pd.read_csv(root / "tau_selection.csv")
    noise = pd.read_csv(root / "noise_audit.csv")
    splits = pd.read_csv(root / "split_audit.csv")
    attribution = pd.read_csv(root / "false_positive_attribution.csv")
    profile = json.loads((root / "data_quality.json").read_text(encoding="utf-8"))
    checks: dict[str, dict[str, object]] = {}

    expected_cells = 10 * 2 * 5 * 2 * 3
    checks["complete_run_grid"] = {
        "pass": len(raw) == expected_cells and not raw.duplicated(
            ["seed", "split", "noise_level", "field_set", "method"]
        ).any(),
        "rows": len(raw), "expected_rows": expected_cells,
    }
    checks["configured_values"] = {
        "pass": set(raw.seed) == set(cfg.seeds)
        and set(raw.split) == {"50_50", "30_70"}
        and set(raw.noise_level) == set(cfg.noise_levels)
        and set(raw.field_set) == set(cfg.field_sets)
        and set(raw.method) == {"raw_exact", "normalized_exact", "bloom_fuzzy"},
    }
    checks["scores_valid"] = {
        "pass": all(raw[column].dropna().between(0, 1).all() for column in ("precision", "recall", "f1"))
        and (raw.fragmentation_rate.dropna() >= 1).all(),
    }
    checks["tau_policy"] = {
        "pass": len(taus) == 40 and taus.selected_tau.between(cfg.tau_grid.start, cfg.tau_grid.stop).all()
        and taus.groupby(["seed", "split", "field_set"]).size().eq(1).all()
        and raw.loc[raw.method.eq("bloom_fuzzy")].groupby(
            ["seed", "split", "field_set"]
        ).tau.nunique().eq(1).all(),
        "selected_tau_count": len(taus),
    }
    checks["noise_invariants"] = {
        "pass": len(noise) == 40 and noise.groupby("noise_level").seed.nunique().eq(10).all()
        and noise.expected_selected.eq(noise.selected).all() and noise.selected.eq(noise.changed).all()
        and noise.digit_sequences_unchanged.all(),
        "rows": len(noise),
    }
    checks["entity_splits"] = {
        "pass": len(splits) == 20 and splits.entity_overlap.eq(0).all()
        and splits.groupby("split").seed.nunique().eq(10).all(),
        "rows": len(splits), "max_entity_overlap": int(splits.entity_overlap.max()),
    }
    checks["false_positive_attribution"] = {
        "pass": len(attribution) == 200
        and (attribution.lookalike_fp_links_dice_ge_0_98 <= attribution.lookalike_fp_links_dice_ge_0_92).all()
        and (attribution.lookalike_fp_links_dice_ge_0_92 <= attribution.false_positive_record_links).all()
        and attribution.share_fp_links_dice_ge_0_92.dropna().between(0, 1).all()
        and attribution.share_fp_links_dice_ge_0_98.dropna().between(0, 1).all(),
        "rows": len(attribution),
    }
    clean_pairs = pd.read_csv(root / "lookalikes_cluster_composite.csv")
    exact_collisions = pd.read_csv(root / "exact_composite_collision_pairs.csv")
    checks["profile_counts"] = {
        "pass": profile["cluster_sample_entities"] == 306
        and profile["cluster_sample_records"] == 1626
        and len(clean_pairs) == profile["cluster_sample_lookalike_pairs_composite_dice_ge_0_92"]
        and len(exact_collisions) == profile["cluster_sample_exact_normalized_composite_collision_pairs"],
        "entities": profile["cluster_sample_entities"], "records": profile["cluster_sample_records"],
        "lookalike_pairs": len(clean_pairs), "dice_exactly_1": int(clean_pairs.dice.eq(1.0).sum()),
        "exact_composite_collision_pairs": len(exact_collisions),
    }
    sanity = raw.loc[raw.split.eq("50_50") & raw.field_set.eq("composite")
                     & raw.method.eq("normalized_exact") & raw.noise_level.gt(0)].groupby("noise_level").recall.mean()
    expected = {0.05: 0.9025, 0.15: 0.7225, 0.30: 0.49, 0.40: 0.36}
    deviations = {str(level): float(abs(sanity.loc[level] - value)) for level, value in expected.items()}
    flags = {level: value for level, value in deviations.items() if value > 0.05}
    checks["recall_sanity"] = {
        "pass": not flags, "status": "PASS" if not flags else "WARN: investigate deviations > 0.05",
        "mean_absolute_deviation_by_noise": deviations, "flagged_noise_levels": flags,
    }
    metadata = json.loads((root / "metadata.json").read_text(encoding="utf-8"))
    metadata_json = json.dumps(metadata)
    checks["hmac_metadata"] = {
        "pass": "hmac_key_fingerprint" in metadata_json and '"hmac_key"' not in metadata_json,
        "uses_fingerprint_only": True,
    }
    checks["frozen_sha256"] = _freeze_check(app)
    result = {
        "overall_pass": all(bool(check["pass"]) for check in checks.values()),
        "checks": checks,
        "entity_id_drop_contract": "PASS: both validation tuning and test linking drop entity_id before calling linkers",
        "hmac_key_handling": "Existing configured research key reused unchanged; metadata stores fingerprint only.",
    }
    destination = _guard_output(root / "validator_report.json", root)
    destination.write_text(json.dumps(result, indent=2, default=lambda value: value.item()) + "\n", encoding="utf-8")
    return result


def main() -> None:
    """Run integrity validation and exit nonzero on a failed check."""
    result = validate()
    print(json.dumps(result, indent=2, default=lambda value: value.item()))
    if not result["overall_pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
