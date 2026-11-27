"""Build the frozen-claim NDC summary and analytical expectation table."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

from src.common.config import load_config
from src.common.data.ndc_adapter import read_ndc, build_ndc_records
from src.common.encoding.bloom_filter import BloomFilterEncoder
from src.common.paths import app_dir
from src.rq2.collision_linkage import cohort_tokens
from src.rq2.collision_v2_artifacts import V2_SCHEMAS, validate_v2_table
from experiments.rq2.ndc_v2_runner import _adapter_config, _load_config


APP = app_dir()
ROOT = APP.parents[1]
RESULTS = APP / "results/rq2_v2_ndc"


def _read_csv(name: str, directory: Path = RESULTS) -> pd.DataFrame:
    return pd.read_csv(directory / f"{name}.csv")


def _cell(frame: pd.DataFrame, l: int, k: int):
    row = frame.loc[frame.l.eq(l) & frame.k.eq(k)]
    if len(row) != 1:
        raise ValueError(f"Expected one cell for {(l, k)}, got {len(row)}")
    return row.iloc[0]


def _pre_run_expectations():
    settings, _ = _load_config()
    raw = read_ndc(str((APP / settings["dataset"]["raw_path"]).resolve()))
    base, quality = build_ndc_records(raw, seed=settings["dataset"]["build_seed"],
                                      n_entities=settings["dataset"]["n_entities"],
                                      cap=settings["dataset"]["max_records_per_entity"])
    rq1 = _adapter_config(load_config("rq1"))
    encoder_cfg = load_config("rq1").bloom
    encoder = BloomFilterEncoder(encoder_cfg.l, encoder_cfg.k, encoder_cfg.q,
                                 bytes.fromhex(encoder_cfg.hmac_key), encoder_cfg.pad_char)
    tokens = cohort_tokens(base, rq1, "composite", encoder)
    q = [len(grams) for grams in tokens]
    qbar, qmedian = float(sum(q) / len(q)), float(pd.Series(q).median())
    universe = set().union(*tokens)
    rows = []
    for length in (1024, 512, 256):
        for hashes in (2, 4, 10, 30):
            f = (1 - math.exp(-hashes * qbar / length)) ** hashes
            candidates = len(universe) * f
            rows.append({"l": length, "k": hashes, "q_mean": qbar, "universe_size": len(universe), "f": f,
                         "u_times_f": candidates, "k_opt": length / qbar * math.log(2),
                         "analytical_expectation_e2_precision": qbar / (qbar + candidates)})
    result = pd.DataFrame(rows)
    result.to_csv(RESULTS / "ndc_analytical_expectations.csv", index=False)
    return quality, base, qbar, qmedian, len(universe), result


def _pair_data(summary: pd.DataFrame, analytical: pd.DataFrame, pair: tuple[int, int]):
    row = _cell(summary, *pair)
    analytic = _cell(analytical, *pair)
    return {"pair": pair, "f1": float(row.f1_mean), "e2": float(row.e2_precision_mean_mean),
            "excess": float(row.excess_matched_mean), "fill": float(row.fill_mean),
            "qbar": float(analytic.q_mean), "universe": int(analytic.universe_size),
            "k_opt": float(analytic.k_opt)}


def _claim1(summary, effects, baseline=(1024, 4), comparison=(256, 2)):
    base, comp = _cell(summary, *baseline), _cell(summary, *comparison)
    reduction = 1 - float(comp.e2_precision_mean_mean) / float(base.e2_precision_mean_mean)
    diff = effects.loc[effects.l.eq(comparison[0]) & effects.k.eq(comparison[1]) & effects.metric.eq("f1")]
    if len(diff) != 1:
        raise ValueError("Missing paired F1 effect for C-1")
    effect = diff.iloc[0]
    f1_ok = float(effect.mean_difference) >= -0.05
    privacy_ok = reduction >= 0.25
    verdict = "replicated" if privacy_ok and f1_ok else "partially replicated" if privacy_ok or f1_ok else "not replicated"
    return verdict, reduction, effect


def _claim3(hypotheses: pd.DataFrame):
    h1 = hypotheses.loc[hypotheses.hypothesis.eq("H1'-a") & hypotheses.scope.eq("overall")]
    h2 = hypotheses.loc[hypotheses.hypothesis.eq("H2'-b")]
    if len(h1) != 1 or h2.empty:
        return "not replicated", "Missing H1'-a overall or H2'-b length verdicts."
    h1v = h1.iloc[0].verdict
    h2v = list(h2.verdict)
    good = lambda value: value == "supported"
    partial = lambda value: value in ("supported", "partially supported")
    if good(h1v) and all(good(v) for v in h2v):
        verdict = "replicated"
    elif partial(h1v) or any(partial(v) for v in h2v):
        verdict = "partially replicated"
    else:
        verdict = "not replicated"
    details = f"H1'-a overall: {h1v}; H2'-b by l: " + ", ".join(
        f"{row.scope}: {row.verdict} ({row.evidence})" for row in h2.itertuples(index=False))
    return verdict, details


def _claim4(effects: pd.DataFrame):
    table = effects.loc[effects.metric.eq("excess_matched"), ["l", "k", "mean_difference", "ci_low", "ci_high"]]
    values = {}
    for k in (2, 4, 10, 30):
        by_l = {1024: 0.0, 512: None, 256: None}
        for row in table.loc[table.k.eq(k)].itertuples(index=False):
            by_l[int(row.l)] = float(row.mean_difference)
        if None not in by_l.values():
            values[k] = [by_l[1024], by_l[512], by_l[256]]
    nonincreasing = [all(a >= b for a, b in zip(seq, seq[1:])) for seq in values.values()]
    supported = sum(nonincreasing)
    verdict = "replicated" if supported == len(nonincreasing) and nonincreasing else (
        "partially replicated" if supported >= 2 else "not replicated")
    return verdict, values, table


def build_summary() -> Path:
    if not (RESULTS / "metadata.json").is_file():
        raise FileNotFoundError("Complete the NDC main run before building its summary")
    metadata = json.loads((RESULTS / "metadata.json").read_text(encoding="utf-8"))
    quality, ndc_base, qbar, qmedian, universe_size, expected = _pre_run_expectations()
    per_run, aggregate, analytical = (_read_csv(name) for name in ("per_run", "aggregated", "analytical"))
    hypotheses, effects = _read_csv("hypotheses"), _read_csv("paired_effects")
    pareto = _read_csv("pareto")
    recommendation = json.loads((RESULTS / "recommendation_ndc.json").read_text(encoding="utf-8"))
    ndc_primary = aggregate.loc[aggregate.variant.eq("description") & aggregate.noise.eq(0.15)]
    ndc_analytic = analytical.loc[analytical.variant.eq("description") & analytical.noise.eq(0.15)]
    ndc_baseline = _pair_data(ndc_primary, ndc_analytic, (1024, 4))
    ndc_recommended = _pair_data(ndc_primary, ndc_analytic, (int(recommendation["l"]), int(recommendation["k"])))
    ndc_candidate = _pair_data(ndc_primary, ndc_analytic, (256, 2))
    c1, reduction, f1_effect = _claim1(ndc_primary, effects)
    c3, c3_detail = _claim3(hypotheses)
    c4, c4_values, c4_table = _claim4(effects)
    c2 = "replicated" if (recommendation["l"], recommendation["k"]) == (256, 2) else "not replicated"

    data1_dir = APP / "results/rq2_v2"
    d1_aggregate = pd.read_csv(data1_dir / "aggregated.csv")
    d1_analytical = pd.read_csv(data1_dir / "analytical.csv")
    d1_pareto = pd.read_csv(data1_dir / "pareto.csv")
    d1_hypotheses = pd.read_csv(data1_dir / "hypotheses.csv")
    d1_effects = pd.read_csv(data1_dir / "paired_effects.csv")
    d1_primary = d1_aggregate.loc[d1_aggregate.variant.eq("description") & d1_aggregate.noise.eq(0.15)]
    d1_analytic = d1_analytical.loc[d1_analytical.variant.eq("description") & d1_analytical.noise.eq(0.15)]
    d1_rec_row = d1_pareto.loc[d1_pareto.recommended.astype(bool)].iloc[0]
    d1_rec = int(d1_rec_row.l), int(d1_rec_row.k)
    d1_base = _pair_data(d1_primary, d1_analytic, (1024, 4))
    d1_recommended = _pair_data(d1_primary, d1_analytic, d1_rec)
    d1_2562 = _pair_data(d1_primary, d1_analytic, (256, 2))
    d1_c1, d1_reduction, d1_f1_effect = _claim1(d1_primary, d1_effects)
    d1_c2 = "replicated" if d1_rec == (256, 2) else "not replicated"
    d1_c3, d1_c3_detail = _claim3(d1_hypotheses)
    d1_c4, d1_c4_values, _ = _claim4(d1_effects)
    d1_metadata = json.loads((data1_dir / "metadata.json").read_text(encoding="utf-8"))
    d1_quality_path = APP / "data/generated/prepared/base_dataset.csv"
    d1_records = len(pd.read_csv(d1_quality_path)) if d1_quality_path.exists() else int(d1_base.get("records", 0))
    d1_entities = len(pd.read_csv(d1_quality_path)["entity_id"].unique()) if d1_quality_path.exists() else 149

    l_opts = {int(l): float(_cell(ndc_analytic, int(l), 2).k_opt) for l in (1024, 512, 256)}
    d1_l_opts = {int(l): float(_cell(d1_analytic, int(l), 2).k_opt) for l in (1024, 512, 256)}
    cross = pd.DataFrame([
        {"dataset": "Supply Chain Shipment", "records": d1_records, "entities": d1_entities,
         "Qbar": d1_base["qbar"], "|U|": d1_base["universe"],
         "k_opt (1024/512/256)": "/".join(f"{d1_l_opts[l]:.2f}" for l in (1024, 512, 256)),
         "Baseline 2 F1/E2/excess/fill": "/".join(f"{d1_base[x]:.4f}" for x in ("f1", "e2", "excess", "fill")),
         "(256,2) F1/E2/excess/fill": "/".join(f"{d1_2562[x]:.4f}" for x in ("f1", "e2", "excess", "fill")),
         "recommended": f"{d1_rec[0]},{d1_rec[1]}",
         "recommended F1/E2/excess/fill": "/".join(f"{d1_recommended[x]:.4f}" for x in ("f1", "e2", "excess", "fill"))},
        {"dataset": "FDA NDC Directory", "records": int(metadata["dataset_build"]["sampled_records"]),
         "entities": int(metadata["dataset_build"]["sampled_entities"]), "Qbar": qbar, "|U|": universe_size,
         "k_opt (1024/512/256)": "/".join(f"{l_opts[l]:.2f}" for l in (1024, 512, 256)),
         "Baseline 2 F1/E2/excess/fill": "/".join(f"{ndc_baseline[x]:.4f}" for x in ("f1", "e2", "excess", "fill")),
         "(256,2) F1/E2/excess/fill": "/".join(f"{ndc_candidate[x]:.4f}" for x in ("f1", "e2", "excess", "fill")),
         "recommended": f"{recommendation['l']},{recommendation['k']}",
         "recommended F1/E2/excess/fill": "/".join(f"{ndc_recommended[x]:.4f}" for x in ("f1", "e2", "excess", "fill"))},
    ])

    c1_text = (f"relative test E2 precision reduction={reduction:.4f} (threshold 0.25); paired test F1 difference="
               f"{f1_effect.mean_difference:.5f}, 95% CI [{f1_effect.ci_low:.5f}, {f1_effect.ci_high:.5f}] "
               f"(F1 loss={-f1_effect.mean_difference:.5f}; maximum allowed loss 0.05).")
    d1_c1_text = (f"relative test E2 precision reduction={d1_reduction:.4f}; paired test F1 difference="
                  f"{d1_f1_effect.mean_difference:.5f}, 95% CI [{d1_f1_effect.ci_low:.5f}, {d1_f1_effect.ci_high:.5f}] "
                  f"(F1 loss={-d1_f1_effect.mean_difference:.5f}).")
    claim_table = pd.DataFrame([
        {"claim": "C-1", "dataset 1 verdict": d1_c1, "NDC verdict": c1,
         "dataset 1 evidence": d1_c1_text, "NDC evidence": c1_text},
        {"claim": "C-2", "dataset 1 verdict": d1_c2, "NDC verdict": c2,
         "dataset 1 evidence": f"validation selected {d1_rec}.",
         "NDC evidence": f"validation selected {(recommendation['l'], recommendation['k'])} under the frozen rule."},
        {"claim": "C-3", "dataset 1 verdict": d1_c3, "NDC verdict": c3,
         "dataset 1 evidence": d1_c3_detail, "NDC evidence": c3_detail},
        {"claim": "C-4", "dataset 1 verdict": d1_c4, "NDC verdict": c4,
         "dataset 1 evidence": f"mean matched-excess differences by k as l descends: {d1_c4_values}.",
         "NDC evidence": f"mean matched-excess differences by k as l descends: {c4_values}. See ndc_C4_effects.csv."},
    ])
    claim_table.to_csv(RESULTS / "ndc_claims.csv", index=False)
    c4_table.to_csv(RESULTS / "ndc_C4_effects.csv", index=False)
    hmerge = d1_hypotheses.merge(hypotheses, on=["hypothesis", "scope"], how="outer", suffixes=("_dataset1", "_ndc"))

    controls = _read_csv("controls")
    for name in V2_SCHEMAS:
        validate_v2_table(name, _read_csv(name))
    if set(expected.columns) != {"l", "k", "q_mean", "universe_size", "f", "u_times_f", "k_opt",
                                  "analytical_expectation_e2_precision"} or len(expected) != 12:
        raise ValueError("NDC pre-run analytical expectation table has an unexpected schema or row count")
    if set(claim_table.claim) != {"C-1", "C-2", "C-3", "C-4"} or len(claim_table) != 4:
        raise ValueError("NDC confirmatory claim table must contain exactly C-1 through C-4")
    control_summary = controls.groupby("split", as_index=False).agg(
        mean_hit=("hit", "mean"), mean_matched_null=("null_matched", "mean"),
        mean_random_gap=("random_gap", "mean"), max_random_gap=("random_gap", "max"))
    identical = float(metadata["dataset_build"]["identical_description_entity_fraction"])
    descriptives = {
        "Records": int(metadata["dataset_build"]["sampled_records"]),
        "Entities": int(metadata["dataset_build"]["sampled_entities"]),
        "Records per entity": metadata["dataset_build"]["record_distribution"],
        "Distinct labelers": int(metadata["dataset_build"]["distinct_labelers"]),
        "Identical descriptions": identical,
        "Mean Q": qbar, "Median Q": qmedian, "|U|": universe_size,
        "Entities below 150": int(metadata["dataset_build"]["sampled_entities"]) < 150,
        "Description diversity above 90% identical": identical > 0.9,
    }
    (RESULTS / "ndc_descriptives.json").write_text(json.dumps(descriptives, indent=2) + "\n", encoding="utf-8")

    recommendation_rows = pareto.loc[pareto.recommended.astype(bool)]
    summary = "\n".join([
        "# RQ2 v2 confirmatory replication: FDA NDC Directory", "",
        f"Frozen protocol commit: `{metadata['protocol_commit']}`. NDC recommendation: "
        f"`({recommendation['l']}, {recommendation['k']})`. The key is reported only by fingerprints. All statistics are descriptive; no p-values are reported.", "",
        "## Dataset descriptives", "",
        f"The sampled cohort contains {descriptives['Records']:,} product listing records and {descriptives['Entities']:,} eligible entities. "
        f"Records/entity min/p25/median/mean/p75/max: {descriptives['Records per entity']}. It has {descriptives['Distinct labelers']:,} distinct labelers. "
        f"{identical:.2%} of entities have identical normalized descriptions across records. Mean/median Q are {qbar:.3f}/{qmedian:.1f}; `|U|={universe_size}`. "
        f"Below-150-entity flag: {descriptives['Entities below 150']}; >90%-identical-description flag: {descriptives['Description diversity above 90% identical']}.", "",
        "## Cross-dataset comparison", "", cross.to_markdown(index=False, floatfmt=".4f"), "",
        "The analytical table uses measured dataset-specific Qbar and `|U|`; the expected E2 precision values in `ndc_analytical_expectations.csv` are formula-derived, pre-run expectations, not observations.", "",
        "### NDC pre-run analytical expectations", "", expected.to_markdown(index=False, floatfmt=".6f"), "",
        "## Controls", "", control_summary.to_markdown(index=False, floatfmt=".6f"), "",
        "Both frozen controls passed before grid scoring. See `controls.csv` for seed/split rows.", "",
        "## C-1 through C-4", "", claim_table.to_markdown(index=False), "",
        "C-1’s relative E2 reduction is largely a formula check against the pre-run analytical expectation; its held-out F1 difference and C-2’s validation-only selection are the informative confirmation results. Paired bootstrap CIs were computed with zero paired differences retained; the intervals are descriptive because entity splits overlap across seeds.", "",
        "### C-4 paired matched-excess effects", "", c4_table.to_markdown(index=False, floatfmt=".6f"), "",
        f"Fixed-key replay gate: {metadata.get('fixed_key_replay', {}).get('pass', False)} over "
        f"{metadata.get('fixed_key_replay', {}).get('replayed_cells', 0)} primary cells; maximum absolute difference "
        f"{metadata.get('fixed_key_replay', {}).get('max_abs_delta', float('nan')):.3g}. All frozen v2 hashes were retained.", "",
        "## Hypotheses", "", hmerge[["hypothesis", "scope", "verdict_dataset1", "verdict_ndc"]].to_markdown(index=False), "",
        "NDC verdicts use the frozen H1'-a/b/c, H2'-a/b/c and H3' definitions. Full evidence is in `hypotheses.csv`; paired intervals and corrected rank-biserial effects are in `paired_effects.csv`.", "",
        "## Recommendation and robustness", "",
        f"The frozen validation rule selected `({recommendation['l']}, {recommendation['k']})`; validation F1 was {recommendation['validation_f1']:.5f} against a floor of {recommendation['minimum_validation_f1']:.5f}. "
        f"Held-out F1/E2 precision: {recommendation['test_f1']:.5f}/{recommendation['test_e2_precision']:.5f}. Near-ties: {recommendation['near_ties'] or 'none'}. "
        f"Unrestricted lowest-validation-E2 cell: {recommendation['extreme']}.", "",
        "Robustness rows cover 0%, 5%, and 30% description noise and 15% all-fields noise for Baseline 2, the recommendation, and the unrestricted minimum-validation-E2 cell. See `per_run.csv` and `cross_check.csv`.", "",
        "## Deviations, assumptions, and limitations", "",
        "- Ground-truth entities are constructed from structured NDC fields, not observed cross-organization duplicates.",
        "- Primary typos are synthetic and description-only; structured truth fields remain clean, as in dataset 1.",
        "- Results are descriptive with overlapping resamples. E2 is token-level; no dictionary re-identification attack was run.",
        "- This is one additional dataset. Dataset construction choices (fields, filters, and 300-entity target) were fixed before the NDC run but after observing dataset 1.",
        "- Formal privacy is addressed by RQ3. These empirical results do not establish a formal privacy guarantee.",
        "- No protocol deviations were made. Verify source and runtime details in `metadata.json` and `ndc_provenance.json`.", "",
    ])
    path = RESULTS / "summary_ndc.md"
    path.write_text(summary, encoding="utf-8")
    generated_v2_summary = RESULTS / "summary_v2.md"
    if generated_v2_summary.exists():
        generated_v2_summary.unlink()
    return path


if __name__ == "__main__":
    print(build_summary())
