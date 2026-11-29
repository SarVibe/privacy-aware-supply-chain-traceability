import React from "react";
import { Answer, DatasetSwitch, Segmented, Verdict } from "./components.jsx";
import { pct } from "./lib.js";

const SMALL = [256, 2];
const f3 = (v) => (v == null ? "—" : v.toFixed(3));
const pts = (v) => `${(v * 100).toFixed(2)}`;

/** One line naming who the attacker is and what is counted. */
function Scope({ children }) {
  return <p className="scope">{children}</p>;
}

function E2Card({ ds, std, small }) {
  return (
    <div className="card">
      <div className="chart-title">Attacker A · guesses text pieces (E2)</div>
      <Scope>Holds the key · knows the q-gram vocabulary · counts correct q-gram tokens · 15% typos · {ds.label}</Scope>
      <div className="tiles" style={{ marginTop: "0.6rem" }}>
        <div className="tile"><div className="label">Token precision (lower = safer)</div>
          <div className="row"><span className="from">{std.attacker.toFixed(2)}</span><span className="arrow">→</span><span className="to">{small.attacker.toFixed(2)}</span></div>
          <div className="note">(1024,4) → (256,2)</div></div>
        <div className="tile"><div className="label">Matching accuracy (F1)</div>
          <div className="row"><span className="from">{pct(std.f1)}</span><span className="arrow">→</span><span className="to">{pct(small.f1)}</span></div>
          <div className="note">(1024,4) → (256,2)</div></div>
      </div>
      <p className="small muted" style={{ marginTop: "0.6rem" }}>Fewer correct text pieces. This is <b>not</b> protection against identifying the whole value (Attacker B).</p>
    </div>
  );
}

const ROWS = [["exact", "Exact hash"], ["bloom_1024_4", "Bloom (1024,4)"], ["bloom_256_2", "Bloom (256,2)"], ["bloom_256_30", "Bloom (256,30)*"]];
const COLS = [["A1_equality", "A1 · own values", "equality"], ["A2_equality", "A2 · clean values", "equality"], ["A2_nearest", "A2 · clean values", "nearest match"]];

function DictionaryCard({ ds }) {
  const [noise, setNoise] = React.useState("0.15");
  const d = ds.followup.attacks.dictionary[noise];
  const s = d.sizes;
  const f130 = ds.cells.find((c) => c.l === 256 && c.k === 30).f1;
  return (
    <div className="card">
      <div className="chart-title">Attacker B · has a list of whole values (dictionary)</div>
      <Scope>Holds the key · encodes every value in the list · counts records identified uniquely and correctly · {ds.label}</Scope>
      <div className="controls" style={{ margin: "0.6rem 0" }}>
        <Segmented label="Typos" value={noise} onChange={setNoise} options={[{ value: "0.15", label: "15%" }, { value: "0.0", label: "0%" }]} />
      </div>
      <table className="simple">
        <thead><tr><th>Encoding</th>{COLS.map(([k, a, b]) => <th key={k} className="num">{a}<div className="small" style={{ textTransform: "none", letterSpacing: 0 }}>{b}</div></th>)}</tr></thead>
        <tbody>
          {ROWS.map(([enc, name]) => (
            <tr key={enc}>
              <td><span className="dot" style={{ background: enc === "exact" ? "var(--orange)" : "var(--blue)" }} />{name}</td>
              {COLS.map(([att]) => {
                const c = d.cells[`${att}|${enc}`];
                if (!c) return <td key={att} className="num muted small">not tested</td>;
                return (
                  <td key={att} className="num"><b>{f3(c.unique_correct)}</b>
                    {c.diff != null && (enc === "bloom_1024_4" || enc === "bloom_256_2") &&
                      <div className="small muted">Δ {c.diff >= 0 ? "+" : ""}{f3(c.diff)} [{f3(c.ci_low)}, {f3(c.ci_high)}]</div>}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <ul className="small muted notes">
        <li>Δ = Bloom − exact, 95% range over 5 rounds (descriptive). Exact hashes allow equality only.</li>
        <li>List size (distinct values, mean over rounds): own values {Math.round(s.closed_world)} ({s.closed_world_min}–{s.closed_world_max}), clean {Math.round(s.clean)} ({s.clean_min}–{s.clean_max}).</li>
        <li>Identifies product text, not a company or a single physical item.</li>
        <li>*(256,30): A1 identification {f3(ds.followup.attacks.dictionary["0.15"].cells["A1_equality|bloom_256_30"].unique_correct)} at 15% typos, with matching accuracy {pct(f130)}.</li>
      </ul>
    </div>
  );
}

function FrequencyCard({ ds }) {
  const f = ds.followup.attacks.frequency, o = ds.followup.attacks.oracle;
  return (
    <div className="card">
      <div className="chart-title">Attacker C · no key, uses how often patterns appear</div>
      <Scope>Frequency attack (E1) and best-informed version (oracle) · 15% typos · {ds.label}</Scope>
      <ul className="plain small">
        <li>Above chance by {pts(f.mean_excess)} points on average (12 settings); at most {pts(f.max_excess)} {f.max_profile}; {f.below_chance.join(", ")} below chance.</li>
        <li>{f.any_beats_chance ? "Some setting beat chance across rounds." : "No setting beat chance across rounds, at any tested condition."}</li>
        <li>Within single rounds (15% only): beat chance only at l = 1024 ({f.within_round_by_l["1024"]} of 20 tests). Smaller filters give the test fewer bits, so this does not show less leakage.</li>
        <li>Oracle on exact hashes: {(o.record_level * 100).toFixed(1)}% of records decoded vs {(o.most_frequent_baseline * 100).toFixed(1)}% by always guessing the most common value (no test).</li>
      </ul>
    </div>
  );
}

function Hypotheses({ ds }) {
  return (
    <div className="card">
      <div className="chart-title">Draft hypotheses, by attacker</div>
      <Scope>Wording pending supervisor confirmation · not pre-specified</Scope>
      <table className="simple">
        <thead><tr><th>Hypothesis</th><th>A · text pieces</th><th>B · dictionary</th><th>C · frequency</th></tr></thead>
        <tbody>
          {ds.hypotheses.map((h) => (
            <tr key={h.id}>
              <td><b>{h.id}</b> {h.text}{h.accuracy && <div className="small muted">{h.accuracy}</div>}</td>
              {h.models.map((m) => <td key={m.model}><Verdict status={m.status} text={m.word} /><div className="small muted">{m.note}</div></td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function RQ2({ data }) {
  const [key, setKey] = React.useState(data.rq2.datasets[0].key);
  const ds = data.rq2.datasets.find((d) => d.key === key);
  const cell = (l, k) => ds.cells.find((c) => c.l === l && c.k === k);
  const std = cell(...ds.baseline), small = cell(...SMALL);
  const sens = ds.followup.attacks.sensitivity;
  return (
    <>
      <section className="page-head">
        <div className="kicker">Research question 2</div>
        <h1>Can smaller fingerprints protect privacy without hurting accuracy?</h1>
        <div className="controls"><DatasetSwitch datasets={data.rq2.datasets} value={key} onChange={setKey} /></div>
        <Answer status="partly" verdict="Depends on the attacker">
          From (1024,4) to (256,2): text-piece precision {std.attacker.toFixed(2)} → {small.attacker.toFixed(2)}; whole-value identification {f3(ds.followup.attacks.dictionary["0.15"].cells["A1_equality|bloom_1024_4"].unique_correct)} → {f3(ds.followup.attacks.dictionary["0.15"].cells["A1_equality|bloom_256_2"].unique_correct)} (exact hash 1.000). Key holder, 15% typos.
        </Answer>
      </section>
      <section className="split">
        <E2Card ds={ds} std={std} small={small} />
        <FrequencyCard ds={ds} />
      </section>
      <section><DictionaryCard ds={ds} /></section>
      <section><Hypotheses ds={ds} /></section>
      <section className="grid2" style={{ alignItems: "start" }}>
        <div className="card">
          <div className="chart-title">Accuracy cost</div>
          <p className="small">Every accuracy change vs (1024,4) is negative ({sens.min_abs.toFixed(3)} to {sens.max_abs.toFixed(3)}), and every 95% range includes 0. Not proof of “no cost”.</p>
        </div>
        <div className="card note-card">
          <div className="chart-title">Shared key · implication</div>
          <p className="small">Algorithm 1 uses one shared key. Anyone holding it, with access to stored filters and a value list, is Attacker B. Analytical point, not a deployment test; record hashes and other fields were not evaluated.</p>
        </div>
      </section>
    </>
  );
}
