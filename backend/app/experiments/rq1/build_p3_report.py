"""Summarize the post-hoc noise extension and its single inferential comparison."""

from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd
from scipy.stats import PermutationMethod, wilcoxon
from tabulate import tabulate

from src.common.evaluation.aggregation import aggregate_runs, complete_seed_differences, mean_ci95_half_width
from src.common.experiment.io import write_csv
from src.common.linking.exact import NORMALIZED_EXACT, RAW_EXACT

TITLE = "Post-hoc analysis (P3, noise extension)"
LEVEL = 0.40
FROZEN = "frozen_single"
RETUNED = "sensitivity_single"
PER_NOISE = "sensitivity_per_noise"
FUZZY = "bloom_fuzzy"
METRICS = ("f1", "precision", "recall", "fragmentation_rate", "tau")
DISPLAY = {RAW_EXACT: "Raw exact", NORMALIZED_EXACT: "Normalized exact", FUZZY: "Pure fuzzy"}


def _table(frame: pd.DataFrame, directory: Path, name: str, title: str, note: str = "") -> None:
    write_csv(frame, directory / f"{name}.csv")
    display = frame.astype(object).where(frame.notna(), "")
    table = tabulate(display, headers="keys", showindex=False, tablefmt="github", floatfmt=".6g")
    (directory / f"{name}.md").write_text(f"# {TITLE} — {title}\n\n{note}\n\n{table}\n", encoding="utf-8")


def _paired(runs: pd.DataFrame) -> pd.DataFrame:
    composite = runs.loc[runs.field_set.eq("composite")]
    exact = composite.loc[composite.method.eq(NORMALIZED_EXACT)]
    rows = []
    for mode in (FROZEN, RETUNED, PER_NOISE):
        fuzzy = composite.loc[composite.method.eq(FUZZY) & composite.tau_mode.eq(mode)]
        delta = complete_seed_differences(exact, fuzzy, "f1")
        mean = float(delta.mean())
        row = {"tau_mode": mode, "mean_f1_difference": mean, "wins": int((delta > 0).sum()), "n_seeds": len(delta)}
        if mode == FROZEN:
            half = mean_ci95_half_width(delta)
            nonzero = np.round(delta, 15)
            nonzero = nonzero[nonzero != 0]
            method = (
                "exact" if len(set(abs(nonzero))) == len(nonzero)
                else PermutationMethod(n_resamples=2 ** len(nonzero))
            )
            row.update(ci95_low=mean - half, ci95_high=mean + half)
            for name, alternative in (("p_one_sided", "greater"), ("p_two_sided", "two-sided")):
                row[name] = float(wilcoxon(nonzero, alternative=alternative, method=method).pvalue) if len(nonzero) else 1.0
        rows.append(row)
    return pd.DataFrame(rows)


def _figure(combined: pd.DataFrame, directory: Path) -> None:
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    plot = combined.loc[combined.field_set.eq("composite")]
    fig, axes = plt.subplots(1, 2, figsize=(10.5, 4.5), layout="constrained")
    fig.suptitle(f"{TITLE} — Composite test results")
    for ax, metric, label in zip(
        axes, ("f1", "fragmentation_rate"), ("Pairwise F1", "Mean clusters per multi-record entity"), strict=True,
    ):
        for method, group in plot.groupby("method", sort=False):
            group = group.sort_values("noise_level")
            ax.plot(group.noise_level * 100, group[f"{metric}_mean"], marker="o", label=DISPLAY[method])
        ax.set(xlabel="Records with typos (%)", ylabel=label, xticks=[0, 5, 15, 30, 40])
        ax.axvline(35, color="0.65", linestyle=":", linewidth=1)
        ax.grid(axis="y", alpha=0.25)
    axes[0].legend()
    fig.savefig(directory / "f1_fragmentation_vs_noise.png", dpi=160)
    plt.close(fig)


def build_report(runs: pd.DataFrame, original: pd.DataFrame, seeds: tuple[int, ...], stage: Path) -> None:
    """Write CSV and Markdown tables plus the composite figure to the runner's staging directory."""
    keys = ["field_set", "method", "tau_mode"]
    primary = runs.loc[runs.tau_mode.isin(("none", FROZEN))]
    _table(
        aggregate_runs(primary, keys, METRICS), stage, "primary_40", "40% primary test metrics",
        "Fuzzy uses the single cutoff stored in the frozen RQ1 test results for each seed and field set.",
    )
    _table(
        aggregate_runs(runs, keys, METRICS), stage, "sensitivity_40", "40% sensitivity test metrics",
        "Sensitivity cutoffs use validation F1 over 0/5/15/30/40% jointly or 40% alone. "
        "The frozen cutoff and exact scores are included for comparison.",
    )
    _table(
        _paired(runs), stage, "paired_40", "40% paired composite F1 differences",
        "Pure fuzzy minus normalized exact within each seed. The primary row gives a 95% t-interval "
        "and exact Wilcoxon signed-rank p-values (greater and two-sided) for this single comparison. "
        "Sensitivity differences and wins are descriptive.",
    )
    historical = original.loc[
        original.seed.isin(seeds) & original.split.eq("test") & original.tau_mode.isin(("none", "single"))
    ].assign(source="Frozen RQ1")
    combined = aggregate_runs(
        pd.concat([historical, primary.assign(source="P3")], ignore_index=True),
        ["field_set", "method", "noise_level", "source"], METRICS,
    ).sort_values(["field_set", "method", "noise_level"])
    _table(
        combined, stage, "descriptive_0_40", "Descriptive test metrics from 0% to 40%",
        "The 0/5/15/30% summaries use saved frozen test rows. The 40% summaries use P3 test rows with frozen tau.",
    )
    _figure(combined, stage)
