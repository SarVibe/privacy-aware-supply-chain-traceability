import React from "react";
import { CartesianGrid, LabelList, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Answer, DatasetSwitch, TipBox, Verdict } from "./components.jsx";
import { pct } from "./lib.js";

const LEVELS = [0.05, 0.15, 0.3];
const P = (x) => Math.round(x * 100);

/** Value label placed above the line when its series is the higher one at that point, below otherwise. */
const smartLabel = (rows, key, other) => function Lbl({ x, y, value, index }) {
  const above = rows[index][key] >= rows[index][other];
  return <text x={x} y={above ? y - 12 : y + 22} textAnchor="middle" fill="var(--text)" fontSize={13} fontWeight={600}>{value}%</text>;
};

/** Plain-language result for one typo level. Only a Holm-significant fuzzy win counts as confirmed. */
function result(s) {
  if (s.diff > 0 && s.p_holm < 0.05) return { status: "yes", text: "Fuzzy better (confirmed)" };
  if (s.diff >= 0.05) return { status: "partly", text: "Fuzzy higher" };
  if (s.diff <= -0.03) return { status: "no", text: "Exact higher" };
  return { status: "partly", text: "About equal" };
}

function AccuracyChart({ ds }) {
  const rows = LEVELS.map((lv) => ({ typos: `${P(lv)}%`, fuzzy: P(ds.series.fuzzy.find((p) => p.noise === lv).mean),
                                     exact: P(ds.series.exact.find((p) => p.noise === lv).mean) }));
  return (
    <div className="card">
      <div className="chart-title">Matching accuracy as typos increase</div>
      <div className="legend">
        <span><span className="dot blue" />Fuzzy matching (fingerprints)</span>
        <span><span className="dot orange" />Exact matching</span>
      </div>
      <ResponsiveContainer width="100%" height={300}>
        <LineChart data={rows} margin={{ top: 24, right: 16, left: 0, bottom: 8 }}>
          <CartesianGrid vertical={false} stroke="var(--grid)" />
          <XAxis dataKey="typos" padding={{ left: 40, right: 40 }} tickLine={false} axisLine={{ stroke: "var(--line)" }} tick={{ fill: "var(--muted)", fontSize: 13 }}
                 label={{ value: "Records with typos", position: "insideBottom", offset: -4, fill: "var(--muted)", fontSize: 12 }} height={44} />
          <YAxis domain={[40, 100]} ticks={[40, 60, 80, 100]} unit="%" tickLine={false} axisLine={false} width={48} tick={{ fill: "var(--muted)", fontSize: 12 }} />
          <Tooltip content={<TipBox />} cursor={{ stroke: "var(--line)" }} />
          <Line dataKey="fuzzy" name="Fuzzy" stroke="var(--blue)" strokeWidth={2.5} dot={{ r: 5, strokeWidth: 2, stroke: "#fff" }} isAnimationActive={false}>
            <LabelList dataKey="fuzzy" content={smartLabel(rows, "fuzzy", "exact")} />
          </Line>
          <Line dataKey="exact" name="Exact" stroke="var(--orange)" strokeWidth={2.5} dot={{ r: 5, strokeWidth: 2, stroke: "#fff" }} isAnimationActive={false}>
            <LabelList dataKey="exact" content={smartLabel(rows, "exact", "fuzzy")} />
          </Line>
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

function ResultTable({ ds }) {
  return (
    <div className="card">
      <div className="chart-title">Which method wins?</div>
      <table className="simple">
        <thead><tr><th>Typos</th><th className="num">Fuzzy</th><th className="num">Exact</th><th>Result</th></tr></thead>
        <tbody>
          {ds.stats.filter((s) => LEVELS.includes(s.noise)).map((s) => {
            const r = result(s);
            return (
              <tr key={s.noise}>
                <td>{P(s.noise)}%</td>
                <td className="num">{pct(ds.series.fuzzy.find((p) => p.noise === s.noise).mean)}</td>
                <td className="num">{pct(ds.series.exact.find((p) => p.noise === s.noise).mean)}</td>
                <td><Verdict status={r.status} text={r.text} /></td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="small muted" style={{ marginTop: "0.6rem" }}>Only “confirmed” passed the test. {ds.test_label} ({ds.rounds} rounds).
        {ds.secondary_split && ` On the ${ds.secondary_split.name} split, the corrected t-test does not confirm 30% (Holm p ${ds.secondary_split.levels[2].p_holm.toFixed(3)}).`}
        {ds.secondary_wilcoxon && ` Secondary Wilcoxon (raw, unadjusted; ${ds.secondary_wilcoxon.note.toLowerCase()}): ${ds.secondary_wilcoxon.levels.map((x) => `${P(x.noise)}% p ${x.p.toFixed(4)}`).join(", ")}.`}</p>
    </div>
  );
}

function Why({ ds }) {
  const w = ds.why["0.05"];
  return (
    <div className="card">
      <div className="chart-title">Why exact wins with few typos (5%)</div>
      <table className="simple">
        <thead><tr><th /><th className="num">Fuzzy</th><th className="num">Exact</th></tr></thead>
        <tbody>
          <tr><td>Real matches found</td><td className="num">{pct(w.fuzzy_found)}</td><td className="num">{pct(w.exact_found)}</td></tr>
          <tr><td>Links that were right</td><td className="num">{pct(w.fuzzy_correct)}</td><td className="num">{pct(w.exact_correct)}</td></tr>
        </tbody>
      </table>
      <p className="small muted" style={{ marginTop: "0.6rem" }}>Exact never links wrongly but misses typos. Fuzzy catches typos but sometimes joins look-alike products.</p>
    </div>
  );
}

function PlanCard({ ds }) {
  const p3 = (v) => (v == null ? "—" : v.toFixed(4));
  const yes = (v, d) => v < 0.05 && d > 0;
  return (
    <div className="card">
      <div className="chart-title">Two tests, both shown (FDA)</div>
      <p className="scope">Planned first: exact Wilcoxon, Holm over 5/15/30/40% (replication plan; adjusted p computed now for disclosure). Used later (post-hoc): corrected t-test, Holm over 5/15/30%. Wilcoxon ignores that rounds overlap.</p>
      <table className="simple" style={{ marginTop: "0.6rem" }}>
        <thead><tr><th>Typos</th><th className="num">Fuzzy</th><th className="num">Exact</th>
          {["50_50", "30_70"].map((s) => <React.Fragment key={s}><th className="num">{s.replace("_", "/")} t-test</th><th className="num">{s.replace("_", "/")} Wilcoxon</th></React.Fragment>)}</tr></thead>
        <tbody>
          {ds.plan["50_50"].map((r, i) => (
            <tr key={r.noise}>
              <td>{P(r.noise)}%{r.noise === 0.4 ? "*" : ""}</td><td className="num">{pct(r.fuzzy_f1)}</td><td className="num">{pct(r.exact_f1)}</td>
              {["50_50", "30_70"].map((s) => { const x = ds.plan[s][i]; return (
                <React.Fragment key={s}>
                  <td className="num">{x.p_nb_holm == null ? "—" : <>{p3(x.p_nb_holm)}{yes(x.p_nb_holm, x.diff) && " ✓"}</>}</td>
                  <td className="num">{p3(x.p_wilcoxon_holm4)}{yes(x.p_wilcoxon_holm4, x.diff) && " ✓"}</td>
                </React.Fragment>); })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="small muted" style={{ marginTop: "0.6rem" }}>Holm-adjusted p; ✓ = fuzzy higher, p &lt; 0.05. Fuzzy/exact shown for the 50/50 split. *40%: a planned level in the replication plan; a labelled extension outside the t-test family.</p>
    </div>
  );
}

function Fragmentation({ ds }) {
  return (
    <div className="card">
      <div className="chart-title">Records split into extra groups (fragmentation)</div>
      <table className="simple">
        <thead><tr><th>Typos</th><th className="num">Fuzzy</th><th className="num">Exact</th></tr></thead>
        <tbody>{LEVELS.map((lv) => <tr key={lv}><td>{P(lv)}%</td><td className="num">{ds.fragmentation[String(lv)].fuzzy.toFixed(2)}</td><td className="num">{ds.fragmentation[String(lv)].exact.toFixed(2)}</td></tr>)}</tbody>
      </table>
      <p className="small muted" style={{ marginTop: "0.6rem" }}>Groups per real product (1.00 is best). Descriptive only, not tested; read with “links that were right”, since over-merging also lowers it.</p>
    </div>
  );
}

export default function RQ1({ data }) {
  const [key, setKey] = React.useState(data.rq1.datasets[0].key);
  const ds = data.rq1.datasets.find((d) => d.key === key);
  const f5 = ds.series.fuzzy.find((p) => p.noise === 0.05).mean;
  const confirmed = ds.stats.filter((s) => LEVELS.includes(s.noise) && result(s).status === "yes").map((s) => `${P(s.noise)}%`);
  return (
    <>
      <section className="page-head">
        <div className="kicker">Research question 1</div>
        <h1>Does fuzzy matching beat exact matching when data has typos?</h1>
        <div className="controls"><DatasetSwitch datasets={data.rq1.datasets} value={key} onChange={setKey} /></div>
        <Answer status={ds.h1_supported ? "yes" : "no"} verdict={ds.h1_supported ? "Hypothesis supported" : "Hypothesis not supported"}>
          Fuzzy matching wins only when typos are common.
          {confirmed.length ? ` Confirmed by the corrected t-test at ${confirmed.join(", ")}.` : " No win confirmed by the corrected t-test."}
          {ds.plan && " The replication plan's pre-specified test gives a different result (below)."}
          {" "}90% goal at 5% typos: {ds.floor_met ? "met" : "not met"} ({pct(f5)}).
        </Answer>
      </section>
      <section className="split">
        <AccuracyChart ds={ds} />
        <ResultTable ds={ds} />
      </section>
      {ds.plan && <section><PlanCard ds={ds} /></section>}
      <section className="grid2" style={{ alignItems: "start" }}><Why ds={ds} /><Fragmentation ds={ds} /></section>
    </>
  );
}
