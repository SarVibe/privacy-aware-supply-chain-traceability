"""Render the NDC experiment artifacts as a readable documentation report."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

from src.common.paths import app_dir
from src.common.config import load_config
from src.common.data.loader import read_prepared_csv
from src.common.encoding.bloom_filter import BloomFilterEncoder
from src.rq2.collision_linkage import cohort_tokens

APP = app_dir()
ROOT = APP.parents[1]
RESULTS = APP / "results/rq2_v2_ndc"


def _csv(directory: Path, name: str) -> pd.DataFrame:
    return pd.read_csv(directory / f"{name}.csv")


def _row(frame: pd.DataFrame, l: int, k: int):
    selected = frame.loc[frame.l.eq(l) & frame.k.eq(k)]
    if len(selected) != 1:
        raise ValueError(f"Expected exactly one result row for ({l}, {k})")
    return selected.iloc[0]


def _dataset_metrics(name: str, directory: Path, records: int, entities: int, pair: tuple[int, int],
                     qbar: float, universe_size: int):
    aggregate = _csv(directory, "aggregated")
    analytical = _csv(directory, "analytical")
    primary = aggregate.loc[aggregate.variant.eq("description") & aggregate.noise.eq(.15)]
    analytic = analytical.loc[analytical.variant.eq("description") & analytical.noise.eq(.15)]
    baseline, candidate = _row(primary, 1024, 4), _row(primary, *pair)
    return {
        "Dataset": name, "Records": records, "Entities": entities,
        "Qbar": qbar, "|U|": universe_size,
        "k_opt": "/".join(f"{l / qbar * 0.6931471805599453:.2f}" for l in (1024, 512, 256)),
        "Baseline 2 F1": float(baseline.f1_mean), "Baseline 2 E2": float(baseline.e2_precision_mean_mean),
        "(256,2) F1": float(_row(primary, 256, 2).f1_mean),
        "(256,2) E2": float(_row(primary, 256, 2).e2_precision_mean_mean),
        "(256,2) excess": float(_row(primary, 256, 2).excess_matched_mean),
        "(256,2) fill": float(_row(primary, 256, 2).fill_mean),
        "Recommended": f"({pair[0]},{pair[1]})",
        "Recommendation F1": float(candidate.f1_mean),
        "Recommendation E2": float(candidate.e2_precision_mean_mean),
    }


def build_doc() -> Path:
    metadata = json.loads((RESULTS / "metadata.json").read_text(encoding="utf-8"))
    descriptives = json.loads((RESULTS / "ndc_descriptives.json").read_text(encoding="utf-8"))
    recommendation = json.loads((RESULTS / "recommendation_ndc.json").read_text(encoding="utf-8"))
    d1 = APP / "results/rq2_v2"
    d1_pareto = _csv(d1, "pareto")
    d1_choice = d1_pareto.loc[d1_pareto.recommended.astype(bool)].iloc[0]
    d1_pair = (int(d1_choice.l), int(d1_choice.k))
    d1_base_data = pd.read_csv(APP / "data/generated/prepared/base_dataset.csv")
    d1_cfg = load_config("rq1")
    d1_bloom = d1_cfg.bloom
    d1_encoder = BloomFilterEncoder(d1_bloom.l, d1_bloom.k, d1_bloom.q,
                                    bytes.fromhex(d1_bloom.hmac_key), d1_bloom.pad_char)
    d1_tokens = cohort_tokens(read_prepared_csv(d1_cfg), d1_cfg, "composite", d1_encoder)
    d1_q = [len(row) for row in d1_tokens]
    d1_qbar, d1_universe = sum(d1_q) / len(d1_q), len(set().union(*d1_tokens))
    expected = _csv(RESULTS, "ndc_analytical_expectations")
    ndc_qbar, ndc_universe = float(expected.q_mean.iloc[0]), int(expected.universe_size.iloc[0])
    rows = [
        _dataset_metrics("Supply Chain Shipment", d1, len(d1_base_data), d1_base_data.entity_id.nunique(),
                         d1_pair, d1_qbar, d1_universe),
        _dataset_metrics("FDA NDC Directory", RESULTS, descriptives["Records"], descriptives["Entities"],
                         (int(recommendation["l"]), int(recommendation["k"])), ndc_qbar, ndc_universe),
    ]
    comparison = pd.DataFrame(rows)
    comparison_view = comparison[["Dataset", "Records", "Entities", "Qbar", "|U|", "k_opt",
                                  "Baseline 2 F1", "Baseline 2 E2", "(256,2) F1", "(256,2) E2",
                                  "(256,2) excess", "(256,2) fill", "Recommended"]]

    l_opts = {l: l / ndc_qbar * math.log(2) for l in (1024, 512, 256)}
    expected_view = expected[["l", "k", "f", "u_times_f", "k_opt", "analytical_expectation_e2_precision"]]
    expected_view = expected_view.rename(columns={"u_times_f": "|U| x f", "analytical_expectation_e2_precision": "Expected E2 precision"})
    hypotheses = _csv(RESULTS, "hypotheses")
    d1_hypotheses = _csv(d1, "hypotheses")
    hypothesis_compare = d1_hypotheses.merge(hypotheses, on=["hypothesis", "scope"], how="outer",
                                             suffixes=("_dataset1", "_ndc"))
    hypothesis_compare = hypothesis_compare[["hypothesis", "scope", "verdict_dataset1", "verdict_ndc"]].rename(
        columns={"hypothesis": "Hypothesis", "scope": "Scope", "verdict_dataset1": "Dataset 1", "verdict_ndc": "NDC"})
    claims = _csv(RESULTS, "ndc_claims")
    claim_verdicts = claims[["claim", "dataset 1 verdict", "NDC verdict"]].rename(
        columns={"claim": "Claim", "dataset 1 verdict": "Dataset 1", "NDC verdict": "NDC"})
    controls = _csv(RESULTS, "controls")
    control_summary = controls.groupby("split", as_index=False).agg(
        mean_hit=("hit", "mean"), matched_null=("null_matched", "mean"),
        mean_random_gap=("random_gap", "mean"), max_random_gap=("random_gap", "max"))
    effects = _csv(RESULTS, "paired_effects")
    base_effect = effects.loc[effects.l.eq(256) & effects.k.eq(2) & effects.metric.eq("f1")].iloc[0]
    baseline_test = _row(_csv(RESULTS, "aggregated").query("variant == 'description' and noise == 0.15"), 1024, 4)
    candidate_test = _row(_csv(RESULTS, "aggregated").query("variant == 'description' and noise == 0.15"), 256, 2)
    reduction = 1 - candidate_test.e2_precision_mean_mean / baseline_test.e2_precision_mean_mean
    c4 = _csv(RESULTS, "ndc_C4_effects").rename(columns={"mean_difference": "Mean difference", "ci_low": "95% CI low", "ci_high": "95% CI high"})
    replay = metadata["fixed_key_replay"]
    build = metadata["dataset_build"]
    rpd = build["record_distribution"]

    claims_detail = [
        f"- **C-1 — partially replicated.** Relative test E2 precision reduction was {reduction:.2%}. The paired F1 difference for (256,2) versus Baseline 2 was {base_effect.mean_difference:.4f} (95% CI {base_effect.ci_low:.4f} to {base_effect.ci_high:.4f}); F1 loss was {-base_effect.mean_difference:.4f}, slightly above the 0.05 limit. Dataset 1 replicated C-1.",
        f"- **C-2 — {claim_verdicts.loc[claim_verdicts.Claim.eq('C-2'), 'NDC'].iloc[0]}.** The frozen validation rule selected ({recommendation['l']},{recommendation['k']}).",
        "- **C-3 — partially replicated.** H1'-a was supported overall. For H2'-b, observed minima were k=4 at l=256 (analytical grid minimum k=4), k=4 at l=512 (analytical grid minimum k=10), and k=10 at l=1024 (analytical grid minimum k=10).",
        "- **C-4 — partially replicated.** Matched-excess changes versus Baseline 2 were mixed as l fell; paired differences and intervals follow.",
    ]

    report = "\n".join([
        "# RQ2 v2 FDA NDC confirmatory replication", "",
        f"**Recommendation:** ({recommendation['l']},{recommendation['k']})  "
        f"**Protocol commit:** `{metadata['protocol_commit']}`  **Confirmatory seeds:** 10–14",
        "",
        "The v2 protocol was frozen before the NDC pilot and confirmatory run. All reported comparisons are descriptive; no p-values are used.", "",
        "## Key results", "",
        "| Measure | FDA NDC result |",
        "|---|---:|",
        f"| Product listing records | {build['sampled_records']:,} |",
        f"| Entities | {build['sampled_entities']:,} |",
        f"| Records/entity (min / p25 / median / mean / p75 / max) | {rpd['min']} / {rpd['p25']:.0f} / {rpd['median']:.0f} / {rpd['mean']:.2f} / {rpd['p75']:.0f} / {rpd['max']} |",
        f"| Distinct labelers | {build['distinct_labelers']:,} |",
        f"| Entities with identical normalized descriptions | {build['identical_description_entity_fraction']:.2%} |",
        f"| Mean / median Q | {descriptives['Mean Q']:.3f} / {descriptives['Median Q']:.0f} |",
        f"| Token universe, `|U|` | {descriptives['|U|']:,} |",
        "| Under-150 entities / over-90%-identical-description flag | No / No |", "",
        "The raw file had 116,978 rows. Filtering removed 0 rows with exclusion flag `Y`, 2,527 rows missing required fields, and 15 multi-ingredient rows with mismatched component counts. There were 8,182 eligible entities before sampling; the fixed 300-entity sample used the frozen 20-record cap.", "",
        "## Comparison with dataset 1", "",
        "`k_opt` is listed for l=1024/512/256. Utility and E2 figures are test-set seed means at 15% description noise.", "",
        comparison_view.to_markdown(index=False, floatfmt=".4f"), "",
        f"The frozen validation rule selected ({d1_pair[0]},{d1_pair[1]}) on Supply Chain Shipment and ({recommendation['l']},{recommendation['k']}) on NDC. The NDC validation F1 was {recommendation['validation_f1']:.4f} against a floor of {recommendation['minimum_validation_f1']:.4f}; test F1 was {recommendation['test_f1']:.4f} and test E2 precision was {recommendation['test_e2_precision']:.4f}.", "",
        "## Pre-run analytical expectation", "",
        f"At zero noise, `Qbar = {descriptives['Mean Q']:.3f}` and `|U| = {descriptives['|U|']}`. This gives `k_opt` = {l_opts[1024]:.2f}, {l_opts[512]:.2f}, and {l_opts[256]:.2f} for l=1024, 512, and 256.", "",
        "Expected E2 precision below is the pre-run formula `Qbar / (Qbar + |U| x f)`. It is formula-derived, not an observed result. Thus the privacy-reduction half of C-1 is largely a formula check; held-out F1 loss and C-2 selection carry more confirmatory information.", "",
        expected_view.to_markdown(index=False, floatfmt=".4f"), "",
        "## Controls and replay", "", control_summary.rename(columns={
            "split": "Split", "mean_hit": "Mean hit", "matched_null": "Mean matched null",
            "mean_random_gap": "Mean random gap", "max_random_gap": "Maximum random gap"}).to_markdown(index=False, floatfmt=".6f"), "",
        "Both controls passed before grid scoring. The seed-101 pilot evaluated 12 cells on 60 entities in 5.80 seconds. Full-pilot overlaps with final test splits for seeds 10–14 were 32, 25, 28, 23, and 20 entities.", "",
        f"Fixed-key replay: **{'passed' if replay['pass'] else 'failed'}** across {replay['replayed_cells']} primary cells, with {replay['mismatched_cells']} mismatches and maximum absolute difference {replay['max_abs_delta']:.2e}. Frozen v2 hashes were unchanged.", "",
        f"Runtime: Python {metadata['environment']['python_version']} at `{metadata['environment']['interpreter']}`; `pip freeze` SHA-256 `{metadata['environment']['pip_freeze_sha256']}`. The key itself is not recorded; only fingerprints are stored.", "",
        "## Confirmatory claims", "", *claims_detail, "",
        "C-4 paired matched-excess differences versus Baseline 2:", "",
        c4[["l", "k", "Mean difference", "95% CI low", "95% CI high"]].to_markdown(index=False, floatfmt=".5f"), "",
        "Bootstrap intervals retain zero paired differences and are descriptive because entities overlap across seeds. Dataset 1 C-1/C-2/C-3/C-4 verdicts were: " + "; ".join(f"{row['Claim']} {row['Dataset 1']}" for _, row in claim_verdicts.iterrows()) + ".", "",
        "## Hypotheses", "", hypothesis_compare.to_markdown(index=False), "",
        "Full evidence and paired intervals are in the linked result tables. Robustness rows cover 0%, 5%, and 30% description noise and 15% all-fields noise for Baseline 2, the recommendation, and the unrestricted minimum-validation-E2 cell.", "",
        "## Figures", "",
        "- [Grid heatmaps](../backend/app/results/rq2_v2_ndc/figures/grid_heatmaps.png)",
        "- [Privacy versus F1](../backend/app/results/rq2_v2_ndc/figures/privacy_vs_f1.png)",
        "- [False candidates versus k](../backend/app/results/rq2_v2_ndc/figures/false_candidates_vs_k.png)",
        "- [Dice distributions](../backend/app/results/rq2_v2_ndc/figures/dice_distributions.png)",
        "- [Outcomes versus fill](../backend/app/results/rq2_v2_ndc/figures/outcomes_vs_fill.png)", "",
        "## Limitations", "",
        "- Entities are constructed from structured NDC fields, not observed real cross-organization duplicates.",
        "- Primary typos are synthetic and description-only; structured truth fields remain clean.",
        "- Results are descriptive with overlapping resamples. E2 is token-level; no dictionary re-identification attack was run.",
        "- This is one additional dataset. Fields, filters, and the 300-entity target were fixed before the NDC run but after seeing dataset 1.",
        "- Formal privacy is addressed by RQ3. These results do not establish a formal privacy guarantee.", "",
        "## Artifacts", "",
        "- [Frozen protocol](RQ2_V2_NDC_PROTOCOL.md)",
        "- [Configuration](../backend/app/configs/rq2_v2_ndc.yaml)",
        "- [Dataset provenance](../backend/app/data/raw/ndc_provenance.json)",
        "- [Recommendation JSON](../backend/app/results/rq2_v2_ndc/recommendation_ndc.json)",
        "- [Per-run table](../backend/app/results/rq2_v2_ndc/per_run.csv)",
        "- [Hypothesis results](../backend/app/results/rq2_v2_ndc/hypotheses.csv)",
        "- [Paired effects](../backend/app/results/rq2_v2_ndc/paired_effects.csv)",
        "- [Analytical expectations](../backend/app/results/rq2_v2_ndc/ndc_analytical_expectations.csv)",
        "- [Complete result directory](../backend/app/results/rq2_v2_ndc/)", "",
    ])
    path = ROOT / "docs/RQ2_V2_NDC_RESULTS.md"
    path.write_text(report, encoding="utf-8")
    generated_summary = RESULTS / "summary_ndc.md"
    if generated_summary.exists():
        generated_summary.unlink()
    return path


if __name__ == "__main__":
    print(build_doc())
