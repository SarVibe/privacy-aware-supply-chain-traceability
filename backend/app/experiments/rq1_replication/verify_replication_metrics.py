"""Independently rescore selected replication runs by explicit pair enumeration."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from experiments.rq1_replication.dataset import _guard_output
from src.common.config import load_config
from src.common.linking.bloom import BloomLinker
from src.common.linking.exact import ExactLinker
from src.common.paths import app_dir, prepared_dir

VERIFY_SEEDS = (0, 4, 9)


def score_by_pairs(truth: pd.Series, predicted: pd.Series) -> dict[str, float | int]:
    """Compute pairwise scores directly over every unordered record pair."""
    if not truth.index.equals(predicted.index):
        raise ValueError("Truth and prediction indexes must align")
    true_values = truth.to_numpy()
    predicted_values = predicted.to_numpy()
    left, right = np.triu_indices(len(truth), 1)
    true_link = true_values[left] == true_values[right]
    predicted_link = predicted_values[left] == predicted_values[right]
    tp = int(np.count_nonzero(true_link & predicted_link))
    predicted_pairs = int(np.count_nonzero(predicted_link))
    true_pairs = int(np.count_nonzero(true_link))
    precision = tp / predicted_pairs if predicted_pairs else (1.0 if true_pairs == 0 else 0.0)
    recall = tp / true_pairs if true_pairs else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    entity_clusters: dict[object, set[object]] = {}
    entity_sizes: dict[object, int] = {}
    for entity, cluster in zip(true_values, predicted_values, strict=True):
        entity_clusters.setdefault(entity, set()).add(cluster)
        entity_sizes[entity] = entity_sizes.get(entity, 0) + 1
    fragmented = [len(entity_clusters[e]) for e, n in entity_sizes.items() if n >= 2]
    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "fragmentation_rate": float(np.mean(fragmented)) if fragmented else float("nan"),
        "n_records": len(truth),
        "n_entities": len(entity_sizes),
        "n_pred_clusters": len(set(predicted_values)),
    }


def run_independent() -> tuple[pd.DataFrame, dict[str, object]]:
    """Recompute all primary-split metrics for seeds 0, 4 and 9."""
    cfg = load_config("rq1_replication")
    root = app_dir() / "results/rq1_replication"
    full_runs = pd.read_csv(root / "raw_runs.csv")
    taus = pd.read_csv(root / "tau_selection.csv")
    base = pd.read_csv(prepared_dir(cfg) / "base_dataset.csv", dtype=str, keep_default_na=False)
    rows: list[dict[str, object]] = []
    metrics = ("precision", "recall", "f1", "fragmentation_rate", "n_records", "n_entities", "n_pred_clusters")
    for seed in VERIFY_SEEDS:
        for level in cfg.noise_levels:
            path = base if level == 0 else app_dir() / f"data/generated_replication/noisy/seed{seed}/noise_{round(level*100):02d}.csv"
            frame = path.copy() if isinstance(path, pd.DataFrame) else pd.read_csv(path, dtype=str, keep_default_na=False)
            split = json.loads((app_dir() / f"data/generated_replication/splits/split_seed{seed}_50_50.json").read_text())
            from src.common.data.splitting import apply_split
            _, test = apply_split(frame, split, cfg)
            rid, eid = cfg.columns.record_id, cfg.columns.entity_id
            truth = test.set_index(rid)[eid]
            features = test.drop(columns=eid)
            if eid in features.columns:
                raise AssertionError("entity_id reached independent scorer linker input")
            for field_set in cfg.field_sets:
                tau = float(taus.loc[
                    taus.seed.eq(seed) & taus.split.eq("50_50") & taus.field_set.eq(field_set), "selected_tau"
                ].iloc[0])
                methods = (
                    ExactLinker("raw_exact", field_set, False, cfg),
                    ExactLinker("normalized_exact", field_set, True, cfg),
                    BloomLinker("bloom_fuzzy", field_set, tau, cfg),
                )
                for linker in methods:
                    labels = linker.link(features)
                    independent = score_by_pairs(truth, labels)
                    expected = full_runs.loc[
                        full_runs.seed.eq(seed) & full_runs.split.eq("50_50")
                        & full_runs.noise_level.eq(level) & full_runs.field_set.eq(field_set)
                        & full_runs.method.eq(linker.name)
                    ].iloc[0]
                    diffs = {metric: abs(float(independent[metric]) - float(expected[metric]))
                             for metric in metrics if metric in ("precision", "recall", "f1", "fragmentation_rate")}
                    for metric in ("n_records", "n_entities", "n_pred_clusters"):
                        diffs[metric] = int(independent[metric]) - int(expected[metric])
                    rows.append({
                        "seed": seed, "split": "50_50", "noise_level": level,
                        "field_set": field_set, "method": linker.name,
                        "max_abs_score_difference": max(diffs[k] for k in ("precision", "recall", "f1", "fragmentation_rate")
                                                         if not np.isnan(diffs[k])),
                        "counts_match": all(diffs[k] == 0 for k in ("n_records", "n_entities", "n_pred_clusters")),
                        "scores_match_1e_12": all(
                            (np.isnan(diffs[k]) if pd.isna(independent[k]) else diffs[k] <= 1e-12)
                            for k in ("precision", "recall", "f1", "fragmentation_rate")
                        ),
                    })
    result = pd.DataFrame(rows)
    summary = {
        "seeds": list(VERIFY_SEEDS),
        "split": "50_50",
        "independent_method": "direct enumeration of all unordered test record pairs; no common metric imports",
        "comparisons": len(result),
        "all_counts_match": bool(result.counts_match.all()),
        "all_scores_match_1e_12": bool(result.scores_match_1e_12.all()),
        "maximum_absolute_score_difference": float(result.max_abs_score_difference.max()),
    }
    return result, summary


def main() -> None:
    """Save the direct-pair metric audit."""
    from src.common.experiment.io import write_csv

    result, summary = run_independent()
    root = app_dir() / "results/rq1_replication"
    write_csv(result, _guard_output(root / "independent_metric_recomputation.csv", root))
    _guard_output(root / "independent_metric_recomputation.json", root).write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
