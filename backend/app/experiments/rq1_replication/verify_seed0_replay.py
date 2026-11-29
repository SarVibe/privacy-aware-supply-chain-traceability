"""Replay the Stage 2 seed-0 primary experiment and compare saved outputs."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from experiments.rq1_replication.dataset import _guard_output
from experiments.rq1_replication.run_replication import execute
from src.common.config import load_config
from src.common.linking.threshold import select_single_tau
from src.common.paths import app_dir


def verify_replay() -> dict[str, object]:
    """Require seed-0 50/50 metrics and validation cutoffs to reproduce."""
    cfg = load_config("rq1_replication")
    replay, taus, _, _ = execute(cfg, seeds=(0,), split_specs=((0.50, "50_50"),))
    root = app_dir() / "results/rq1_replication"
    stage2 = pd.read_csv(root / "seed0_primary_runs.csv")
    stage2["split"] = "50_50"
    metrics = ("precision", "recall", "f1", "fragmentation_rate", "n_records", "n_entities", "n_pred_clusters")
    keys = ("seed", "split", "noise_level", "method", "field_set")
    old = stage2.sort_values(list(keys)).reset_index(drop=True)
    new = replay.sort_values(list(keys)).reset_index(drop=True)
    if len(old) != len(new) or not old[list(keys)].equals(new[list(keys)]):
        raise AssertionError("Seed-0 replay run keys differ from Stage 2")
    comparisons: dict[str, float] = {}
    for metric in metrics:
        old_values, new_values = old[metric].to_numpy(dtype=float), new[metric].to_numpy(dtype=float)
        comparisons[metric] = float(np.nanmax(np.abs(old_values - new_values)))
    metrics_match = all(value <= 1e-12 for value in comparisons.values())

    stage2_tau = pd.read_csv(root / "seed0_validation_tau.csv")
    tau_differences = {}
    for field in cfg.field_sets:
        expected = select_single_tau(stage2_tau.loc[stage2_tau.field_set.eq(field)])
        actual = float(taus.loc[taus.field_set.eq(field), "selected_tau"].iloc[0])
        tau_differences[field] = {"stage2_tau": expected, "replay_tau": actual, "equal": expected == actual}
    summary = {
        "run_keys_match": True,
        "metrics_match_1e_12": metrics_match,
        "max_abs_metric_differences": comparisons,
        "tau_choices": tau_differences,
        "replay_reproduced": metrics_match and all(row["equal"] for row in tau_differences.values()),
    }
    if not summary["replay_reproduced"]:
        raise AssertionError(f"Seed-0 replay did not reproduce: {summary}")
    return summary


def main() -> None:
    """Save and print the replay verdict."""
    from src.common.experiment.io import write_csv

    summary = verify_replay()
    root = app_dir() / "results/rq1_replication"
    write_csv(summary_to_frame(summary), _guard_output(root / "seed0_replay_metrics.csv", root))
    _guard_output(root / "seed0_replay.json", root).write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))


def summary_to_frame(summary: dict[str, object]) -> pd.DataFrame:
    """Flatten replay score differences for tabular inspection."""
    return pd.DataFrame([
        {"metric": name, "max_abs_difference": value}
        for name, value in summary["max_abs_metric_differences"].items()
    ])


if __name__ == "__main__":
    main()
