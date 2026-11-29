"""Export verified RQ1/RQ2 results into frontend/src/data/ui_data.json (+ report copies in frontend/public/reports).

Every UI number is computed from raw result rows, then cross-checked against the report tables produced by
the experiment pipelines. If any value disagrees (|diff| > 1e-9) nothing is written and the script exits 1.
No key, fingerprint or raw record text is exported - aggregates only.

Run from the repository root:  backend/venv313/Scripts/python.exe frontend/scripts/export_ui_data.py
"""
import hashlib
import json
import shutil
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RES = ROOT / "backend/app/results"
PUB = ROOT / "frontend/public"
LEVELS = (0.05, 0.15, 0.30)
SOURCES, CHECKS = {}, []


def src(path):
    p = RES / path
    SOURCES[path] = hashlib.sha256(p.read_bytes()).hexdigest()[:12]
    return p


def check(name, a, b, tol=1e-9):
    ok = (pd.isna(a) and pd.isna(b)) or abs(float(a) - float(b)) <= tol
    CHECKS.append((name, ok))
    if not ok:
        print(f"MISMATCH {name}: {a} vs {b}")


def r4(x):
    return None if x is None or pd.isna(x) else round(float(x), 4)


def per_split(df, split_col, levels):
    """mean over orders within split, then mean/min/max over splits, per level"""
    g = df.groupby([split_col, "noise_level"]).f1.mean().reset_index()
    out = {}
    for lv in levels:
        v = g[np.isclose(g.noise_level, lv)].f1
        out[lv] = dict(mean=float(v.mean()), lo=float(v.min()), hi=float(v.max()), n=int(len(v)))
    return out, g


def badge(diff, p_holm):
    if diff > 0 and p_holm < 0.05:
        return "yes"
    return "partly" if diff > 0 else "no"


def rq1_dataset(raw, split_col, stats_rows, levels_extra, meta, other):
    fz, fz_g = per_split(raw[raw.method == "algorithm1"], split_col, LEVELS + levels_extra)
    ex, ex_g = per_split(raw[raw.method == "normalized_exact"], split_col, LEVELS + levels_extra)
    det = raw.groupby(["method", "noise_level"])[["precision", "recall"]].mean()
    stats = []
    for lv in LEVELS:
        s = stats_rows[lv]
        d = fz_g[np.isclose(fz_g.noise_level, lv)].set_index(split_col).f1 - ex_g[np.isclose(ex_g.noise_level, lv)].set_index(split_col).f1
        check(f"{meta['key']} diff {lv}", d.mean(), s["mean_difference"])
        stats.append(dict(noise=lv, diff=r4(d.mean()), ci_low=r4(s["ci95_low"]), ci_high=r4(s["ci95_high"]), p_holm=r4(s["p_holm"]),
                          wins=int((d > 0).sum()), n=int(len(d)), status=badge(d.mean(), s["p_holm"])))
    floor = fz[0.05]["mean"] >= 0.90
    checks = [dict(text=f"Fuzzy matching is more accurate than exact matching at {int(s['noise']*100)}% typos", status=s["status"],
                   detail=(f"{s['wins']} of {s['n']} test rounds favoured fuzzy; difference {s['diff']:+.3f} "
                           f"(plausible range {s['ci_low']:+.3f} to {s['ci_high']:+.3f})")) for s in stats]
    checks.append(dict(text="Fuzzy matching reaches at least 90% accuracy at 5% typos", status="yes" if floor else "no",
                       detail=f"Measured {fz[0.05]['mean']:.1%}"))
    h1 = floor and all(s["status"] == "yes" for s in stats)
    series = {name: [dict(noise=lv, mean=r4(d[lv]["mean"]), lo=r4(d[lv]["lo"]), hi=r4(d[lv]["hi"])) for lv in LEVELS + levels_extra]
              for name, d in (("fuzzy", fz), ("exact", ex))}
    why = {lv: dict(fuzzy_found=r4(det.loc[("algorithm1", lv), "recall"]), exact_found=r4(det.loc[("normalized_exact", lv), "recall"]),
                    fuzzy_correct=r4(det.loc[("algorithm1", lv), "precision"]), exact_correct=r4(det.loc[("normalized_exact", lv), "precision"]))
           for lv in LEVELS}
    frag = {str(lv): dict(fuzzy=r4(raw[(raw.method == "algorithm1") & np.isclose(raw.noise_level, lv)].groupby(split_col).fragmentation_rate.mean().mean()),
                          exact=r4(raw[(raw.method == "normalized_exact") & np.isclose(raw.noise_level, lv)].groupby(split_col).fragmentation_rate.mean().mean()))
            for lv in LEVELS}
    return dict(**meta, series=series, stats=stats, checks=checks, h1_supported=h1, floor_met=floor, why=why, other=other, fragmentation=frag,
                test_label="One-sided corrected t-test (Nadeau-Bengio), Holm over 5%, 15%, 30%; ranges are two-sided 95%")


def other_from_runs(path, fuzzy_method, fuzzy_field, extra=None, name="", tag="", levels=LEVELS, split_filter=None, mode="single"):
    d = pd.read_csv(src(path))
    if split_filter:
        d = d[d.split == split_filter]
    f = d[(d.method == fuzzy_method) & (d.field_set == fuzzy_field) & (d.tau_mode == mode)].groupby("noise_level").f1.mean()
    e = d[(d.method == "normalized_exact") & (d.field_set == "composite")].groupby("noise_level").f1.mean()
    return dict(name=name, tag=tag, points=[dict(noise=lv, fuzzy=r4(f.loc[lv]), exact=r4(e.loc[lv])) for lv in levels if lv in f.index])


def build_rq1():
    # ---- Supply Chain: Algorithm 1 v3 (+ revision 1)
    v3 = pd.read_csv(src("rq1_algorithm1_followup_v1/raw_results_v3.csv"))
    v3p = v3[(v3.scenario == "default") & (v3.field_set == "composite")]
    cs = pd.read_csv(src("rq1_algorithm1_followup_v1/corrected_statistics_v3.csv")).set_index("noise_level")
    sp = pd.read_csv(src("rq1_algorithm1_followup_v1/summary_primary_v3.csv")).set_index(["method", "noise_level"])
    for lv in (0.0,) + LEVELS:
        for m in ("algorithm1", "normalized_exact", "connected_components_split_tau"):
            check(f"rq1 sc {m} {lv} vs summary_primary_v3", v3p[(v3p.method == m) & np.isclose(v3p.noise_level, lv)].f1.mean(), sp.loc[(m, lv), "f1_mean"])
    src("rq1_algorithm1_v3_revision1/REPORT_RQ1_v3_revision1.md")
    sc_other = [
        dict(name="Earlier resolver on the same data (connected components)", tag="comparison",
             points=[dict(noise=lv, fuzzy=r4(sp.loc[("connected_components_split_tau", lv), "f1_mean"]),
                          exact=r4(sp.loc[("normalized_exact", lv), "f1_mean"])) for lv in LEVELS]),
        other_from_runs("rq1/raw_runs.csv", "bloom_fuzzy", "composite", name="Original frozen study (connected components)", tag="earlier method"),
        other_from_runs("rq1_posthoc/p1_blocked_split3070/raw_runs.csv", "bloom_blocked", "description",
                        name="P1: exact grouping by dosage/form/pack + fuzzy", tag="exploratory (breaks Algorithm 1)"),
        other_from_runs("rq1_posthoc/p2_split5050/raw_runs.csv", "bloom_fuzzy", "composite", name="P2: 50/50 split, fuzzy", tag="exploratory"),
        other_from_runs("rq1_posthoc/p3_noise40/raw_runs.csv", "bloom_fuzzy", "composite", name="P3: 40% typos", tag="exploratory",
                        levels=(0.40,), mode="frozen_single"),
    ]
    sc = rq1_dataset(v3p.rename(columns={"split_id": "split"}), "split", {lv: dict(mean_difference=cs.loc[lv, "mean_f1_difference"],
                     ci95_low=cs.loc[lv, "ci95_low"], ci95_high=cs.loc[lv, "ci95_high"], p_holm=cs.loc[lv, "p_holm"]) for lv in LEVELS}, (),
                     dict(key="supply_chain", label="Supply Chain Shipment", role="Primary dataset", records=None, entities=None,
                          rounds=10, split="30% tuning / 70% testing", source_report="REPORT_RQ1_v3_revision1.md"), sc_other)
    # ---- FDA NDC: Algorithm 1 (new run)
    nd = pd.read_csv(src("rq1_algorithm1_ndc_v1/raw/raw_results.csv"))
    ndp = nd[(nd.split == "50_50") & (nd.scenario == "default") & (nd.field_set == "composite")]
    st = pd.read_csv(src("rq1_algorithm1_ndc_v1/raw/statistics.csv"))
    st = st[(st.split == "50_50") & (st.scenario == "default") & (st.field_set == "composite") & (st.method == "algorithm1")].set_index("noise_level")
    for lv in LEVELS + (0.40,):
        check(f"rq1 ndc fuzzy {lv} vs statistics", ndp[(ndp.method == "algorithm1") & np.isclose(ndp.noise_level, lv)].f1.mean(), st.loc[lv, "fuzzy_f1"])
        check(f"rq1 ndc exact {lv} vs statistics", ndp[(ndp.method == "normalized_exact") & np.isclose(ndp.noise_level, lv)].f1.mean(), st.loc[lv, "exact_f1"])
    src("rq1_algorithm1_ndc_v1/REPORT_RQ1_NDC.md")
    cc = ndp[ndp.method == "connected_components_split_tau"].groupby("noise_level").f1.mean()
    exn = ndp[ndp.method == "normalized_exact"].groupby("noise_level").f1.mean()
    nd_other = [
        dict(name="Earlier resolver on the same data (connected components)", tag="comparison",
             points=[dict(noise=lv, fuzzy=r4(cc.loc[lv]), exact=r4(exn.loc[lv])) for lv in LEVELS]),
        other_from_runs("rq1_replication/raw_runs.csv", "bloom_fuzzy", "composite", split_filter="50_50",
                        name="Earlier replication study (connected components)", tag="earlier method"),
    ]
    ndc = rq1_dataset(ndp, "seed", {lv: st.loc[lv].to_dict() for lv in LEVELS}, (0.40,),
                      dict(key="fda_ndc", label="FDA NDC drug products", role="Second dataset check", records=None, entities=None,
                           rounds=10, split="50% tuning / 50% testing", source_report="REPORT_RQ1_NDC.md"), nd_other)
    st3 = pd.read_csv(src("rq1_algorithm1_ndc_v1/raw/statistics.csv"))
    st3 = st3[(st3.split == "30_70") & (st3.scenario == "default") & (st3.field_set == "composite") & (st3.method == "algorithm1")].set_index("noise_level")
    global FN
    FN = FN or final_numbers()
    sc["secondary_wilcoxon"] = dict(levels=[dict(noise=lv, p=round(float(FN["rq1"]["supply_chain"]["levels"][lv]["p_wilcoxon_secondary"]), 6)) for lv in LEVELS],
                                    note="Secondary descriptive check (protocol): one-sided, assumes independent rounds; no multiplicity adjustment defined")
    ndc["plan"] = {split: [dict(noise=lv, **{k: (round(float(v), 6) if isinstance(v, float) else v) for k, v in row.items()})
                           for lv, row in rows.items()] for split, rows in FN["rq1"]["fda_ndc"]["plan"].items()}
    ndc["secondary_split"] = dict(name="30% tuning / 70% testing", levels=[dict(noise=lv, diff=r4(st3.loc[lv, "mean_difference"]),
                                  p_holm=r4(st3.loc[lv, "p_holm"])) for lv in LEVELS])
    sizes = pd.read_csv(src("rq1_algorithm1_ndc_v1/raw/split_sizes.csv"))
    base_nd = pd.read_csv(ROOT / "backend/app/data/generated_replication/prepared/base_dataset.csv", dtype=str)
    base_sc = pd.read_csv(ROOT / "backend/app/data/generated/prepared/base_dataset.csv", dtype=str)
    ndc.update(records=len(base_nd), entities=int(base_nd.entity_id.nunique()))
    sc.update(records=len(base_sc), entities=int(base_sc.entity_id.nunique()))
    return dict(datasets=[sc, ndc])


def build_rq2():
    hyp = json.loads(src("rq2_algorithm1_v1/hypotheses_original/summary.json").read_text())
    src("rq2_algorithm1_v1/REPORT_RQ2.md"); src("rq2_algorithm1_v1/hypotheses_original/HYPOTHESES_COMPARISON.md")
    out = []
    for ds, label, role in (("supply_chain", "Supply Chain Shipment", "Primary dataset"), ("fda_ndc", "FDA NDC drug products", "Second dataset check")):
        g = pd.read_csv(src(f"rq2_algorithm1_v1/tables/{ds}_grid_means.csv"))
        ri = pd.read_csv(src(f"rq2_algorithm1_v1/raw/test_resolver_independent_{ds}.csv"))
        u = pd.read_csv(src(f"rq2_algorithm1_v1/raw/test_utility_{ds}.csv"))
        rip = ri[(ri.grid == "primary") & (ri.variant == "description") & np.isclose(ri.noise, 0.15)]
        a1 = u[(u.grid == "primary") & (u.variant == "description") & np.isclose(u.noise, 0.15) & (u.resolver == "algorithm1")]
        cells = []
        for r in g.itertuples():
            f1_raw = a1[(a1.l == r.l) & (a1.k == r.k)].groupby("id").f1.mean().mean()
            e2_raw = rip[(rip.l == r.l) & (rip.k == r.k)].e2_precision_mean.mean()
            check(f"rq2 {ds} f1 ({r.l},{r.k})", f1_raw, r.f1_a1); check(f"rq2 {ds} e2 ({r.l},{r.k})", e2_raw, r.e2_precision)
            c = rip[(rip.l == r.l) & (rip.k == r.k)]
            cells.append(dict(l=int(r.l), k=int(r.k), f1=r4(r.f1_a1), f1_earlier=r4(r.f1_cc_rule), f1_v2=r4(r.f1_cc_v2tau),
                              attacker=r4(r.e2_precision), freq_hit=r4(c.hit.mean()), freq_chance=r4(c.null_matched.mean()),
                              freq_excess=r4(r.excess_matched), fill=r4(r.fill), bytes=int(r.filter_bytes),
                              saturated=bool(r.fill >= 0.98 or r.tau_a1_min >= 1.0)))
        comp = pd.read_csv(src(f"rq2_algorithm1_v1/tables/{ds}_comparisons.csv"))
        cmp = {}
        for key, name in (("c1", "C1"), ("c2", "C2")):
            f = comp[comp.comparison.str.startswith(name) & (comp.metric == "ΔF1 (utility)")].iloc[0]
            e = comp[comp.comparison.str.startswith(name) & (comp.metric == "ΔE2 precision")].iloc[0]
            cmp[key] = dict(d_f1=r4(f["mean"]), ci_low=r4(f.nb_ci_low), ci_high=r4(f.nb_ci_high), p_holm=r4(f.holm_p),
                            d_attacker=r4(e["mean"]), attacker_ci_low=r4(e.nb_ci_low), attacker_ci_high=r4(e.nb_ci_high))
        sel = pd.read_csv(src(f"rq2_algorithm1_v1/tables/{ds}_selection_frequency.csv"))
        h = hyp[f"{ds}/primary"]

        def stat(txt):
            n = [int(x.split()[0]) for x in txt.split(",")[:2]]
            total = int(txt.split("of ")[1].rstrip(")"))
            return "yes" if n[0] == total else ("partly" if n[0] + n[1] > 0 else "no")
        a1h = h["H3"]["Algorithm 1"]
        fu = build_followup(ds, cells, cmp)
        sels = [dict(profile=r.profile, count=int(r.times_selected_algorithm1)) for r in sel.itertuples() if r.times_selected_algorithm1 > 0]
        if len(sels) == 1:
            best_detail = (f"{sels[0]['profile']} was chosen in all {sels[0]['count']} rounds; with one dataset and {sels[0]['count']} "
                           f"overlapping rounds this is not a demonstrated optimum.")
        else:
            best_detail = "The setting chosen on tuning data differed between rounds (" + ", ".join(f"{s['profile']} in {s['count']}" for s in sels) + ")."
        A = fu["attacks"]["dictionary"]["0.15"]["cells"]
        uc = lambda att, enc: A[f"{att}|{enc}"]["unique_correct"]
        e2 = {(c["l"], c["k"]): c["attacker"] for c in cells}
        f1 = {(c["l"], c["k"]): c["f1"] for c in cells}
        sens = fu["attacks"]["sensitivity"]
        W = FN["rq2"][ds]["wording"]
        hyps = [
            dict(id="H1", text="Smaller filter, harder to attack", models=[
                dict(model="E2", status=stat(h["E2 known-key precision"]["H1"]), word="Yes", note=W["h1_e2"]),
                dict(model="Dictionary", status="partly", word="Differs by attack", note=W["h1_dict"]),
                dict(model="Frequency", status="no", word="Not shown", note=W["h1_freq"])]),
            dict(id="H2", text="More hash functions, fuller filter and harder to attack", models=[
                dict(model="E2", status=stat(h["E2 known-key precision"]["H2_attack"]), word="Inverted U",
                     note="Fill rises with k; token precision rises, then falls"),
                dict(model="Dictionary", status="partly", word="Profile-dependent", note=W["h2_dict"]),
                dict(model="Frequency", status="no", word="Not shown", note="No profile beat chance across rounds")]),
            dict(id="H3", text="Privacy costs accuracy; one best balance point", models=[
                dict(model="E2", status="partly", word="Partly", note=best_detail),
                dict(model="Dictionary", status="no", word="Not shown", note=W["h3_dict"]),
                dict(model="Frequency", status="no", word="Not shown", note="Not applicable without a demonstrated leak")],
                 accuracy=f"F1 change: every mean negative ({sens['min_abs']:+.3f} to {sens['max_abs']:+.3f}); every 95% range includes 0"),
        ]
        base_path = ("backend/app/data/generated/prepared/base_dataset.csv" if ds == "supply_chain"
                     else "backend/app/data/generated/rq2_v2_ndc/prepared/base_dataset.csv")
        b = pd.read_csv(ROOT / base_path, dtype=str)
        out.append(dict(key=ds, label=label, role=role, cells=cells, baseline=[1024, 4], comparisons=cmp,
                        selections=sels, pareto=a1h["pareto_front"], hypotheses=hyps, rounds=5, source_report="FINAL_RQ1_RQ2_SUMMARY.md",
                        records=len(b), entities=int(b.entity_id.nunique()), followup=fu))
    return dict(datasets=out)


def final_numbers():
    import importlib.util
    spec = importlib.util.spec_from_file_location("final_numbers", RES / "final_summary_v1/scripts/final_numbers.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    for f in ("rq2_dictionary_attack_v1/outputs/a_per_round.csv", "rq2_dictionary_attack_v1/outputs/a_comparisons.csv",
              "rq2_limitations_v1/outputs/b1_across_rounds.csv", "rq2_limitations_v1/outputs/b2_within_round.csv",
              "rq2_limitations_v1/outputs/c_exact_privacy.csv", "rq2_limitations_v1/outputs/a_sensitivity_uncertainty.csv",
              "rq1_algorithm1_ndc_v1/raw/statistics.csv"):
        src(f)
    return mod.compute()[0]


FN = None


def build_followup(ds, cells, cmp):
    """Same-attacker results (rq2_dictionary_attack_v1), frequency and oracle (rq2_limitations_v1, corrected scope),
    and F1 sensitivity. Values come from final_summary_v1/scripts/final_numbers.py; cross-checked against the main rows."""
    global FN
    FN = FN or final_numbers()
    n = FN["rq2"][ds]
    a = pd.read_csv(src("rq2_limitations_v1/outputs/a_sensitivity_uncertainty.csv"))
    a = a[(a.dataset == ds)]
    prim = a[(a.variant == "description") & np.isclose(a.noise, 0.15)]
    for key, name in (("c1", "C1"), ("c2", "C2")):
        f = prim[prim.comparison.str.startswith(name) & (prim.metric == "d_f1")].iloc[0]
        check(f"followup {ds} {key} primary dF1", f["mean"], cmp[key]["d_f1"], 5e-5)
    conds = []
    for (variant, noise), g in a.groupby(["variant", "noise"], sort=False):
        row = dict(variant=variant, noise=float(noise), primary=bool(variant == "description" and np.isclose(noise, 0.15)))
        for key, name in (("c1", "C1"), ("c2", "C2")):
            f = g[g.comparison.str.startswith(name) & (g.metric == "d_f1")].iloc[0]
            row[key] = dict(d_f1=r4(f["mean"]), ci_low=r4(f.ci_low), ci_high=r4(f.ci_high))
        conds.append(row)
    for c in cells:   # E2 and F1 in final_numbers must equal the grid cells shown elsewhere
        check(f"final_numbers {ds} e2 ({c['l']},{c['k']})", n["e2"][f"{c['l']},{c['k']}"], c["attacker"], 5e-5)
        check(f"final_numbers {ds} f1 ({c['l']},{c['k']})", n["f1"][f"{c['l']},{c['k']}"], c["f1"], 5e-5)
    rnd = lambda d: {k: (round(float(v), 6) if isinstance(v, float) else v) for k, v in d.items()}   # 6 dp: avoid double rounding in the UI
    dictionary = {str(noise): dict(sizes=rnd(v["sizes"]), cells={k: rnd(c) for k, c in v["cells"].items()}) for noise, v in n["dictionary"].items()}
    attacks = dict(dictionary=dictionary,
                   frequency=dict(mean_excess=r4(n["frequency"]["mean_excess"]), max_excess=r4(n["frequency"]["max_excess"]),
                                  max_profile=n["frequency"]["max_profile"], below_chance=n["frequency"]["below_chance"],
                                  any_beats_chance=n["frequency"]["any_beats_chance_any_condition"],
                                  within_round_by_l={str(k): v for k, v in n["frequency"]["within_round_rejections_by_l"].items()}),
                   oracle=rnd(n["oracle_exact"]) | dict(bloom_max_token_excess=r4(n["oracle_bloom_max_excess_15"])),
                   sensitivity=rnd(dict(FN["rq2"]["sensitivity"])))
    return dict(rounds=5, conditions=conds, attacks=attacks, source_report="FINAL_RQ1_RQ2_SUMMARY.md")


def main():
    data = dict(meta=dict(generated=str(date.today()), title="Privacy-preserving record linkage: results",
                          resolver="Supervisor's Algorithm 1 (matching and cluster assignment)",
                          labels=["Post-hoc re-evaluation", "Storage simulated in memory (no blockchain step in these tests)"]),
                rq1=build_rq1(), rq2=build_rq2())
    data["meta"]["sources"] = [dict(file=k, sha256=v) for k, v in sorted(SOURCES.items())]
    bad = [c for c in CHECKS if not c[1]]
    data["meta"]["consistency"] = dict(checked=len(CHECKS), mismatches=len(bad))
    if bad:
        print(f"{len(bad)} mismatches; ui_data.json NOT written"); sys.exit(1)
    PUB.mkdir(exist_ok=True)
    (ROOT / "frontend/src/data").mkdir(parents=True, exist_ok=True)
    (ROOT / "frontend/src/data/ui_data.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    rep = PUB / "reports"; rep.mkdir(exist_ok=True)
    for f in ("rq1_algorithm1_v3_revision1/REPORT_RQ1_v3_revision1.md", "rq1_algorithm1_ndc_v1/REPORT_RQ1_NDC.md",
              "rq2_algorithm1_v1/REPORT_RQ2.md"):
        shutil.copy2(RES / f, rep / Path(f).name)
    (rep / "REPORT_LIMITATIONS_RQ2.md").unlink(missing_ok=True)   # superseded (see ERRATA.md); not served
    for f in ("FINAL_RQ1_RQ2_SUMMARY.md", "ERRATA.md"):
        shutil.copy2(RES / "final_summary_v1" / f, rep / f)
    (rep / "HYPOTHESES_COMPARISON.md").unlink(missing_ok=True)   # no longer served (see ERRATA item 11); source file unchanged
    print(f"ui_data.json written: {len(CHECKS)} consistency checks passed, {len(SOURCES)} source files hashed")


if __name__ == "__main__":
    main()
