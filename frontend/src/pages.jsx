import React from "react";
import { Verdict } from "./components.jsx";
import { GLOSSARY, pct } from "./lib.js";

export function Home({ data, go }) {
  const rq1 = data.rq1.datasets[0], rq2 = data.rq2.datasets[0];
  const at = (s, lv) => s.find((p) => p.noise === lv).mean;
  const c = (l, k) => rq2.cells.find((x) => x.l === l && x.k === k);
  const d1 = (enc) => rq2.followup.attacks.dictionary["0.15"].cells[`A1_equality|${enc}`].unique_correct;
  return (
    <>
      <section className="hero">
        <h1>Linking product records privately</h1>
        <p>Organisations compare encrypted fingerprints of their records, not the records themselves. We tested how accurate and how private this is.</p>
      </section>
      <section className="grid2">
        <div className="card qcard">
          <div className="small muted">Question 1</div>
          <div className="q">Does fuzzy matching beat exact matching when records have typos?</div>
          <div><Verdict status="partly" text="Only with many typos" /></div>
          <div className="pair">
            <div><span>5% typos</span><b><span className="dot blue" />{pct(at(rq1.series.fuzzy, 0.05))}</b><b><span className="dot orange" />{pct(at(rq1.series.exact, 0.05))}</b></div>
            <div><span>30% typos</span><b><span className="dot blue" />{pct(at(rq1.series.fuzzy, 0.3))}</b><b><span className="dot orange" />{pct(at(rq1.series.exact, 0.3))}</b></div>
          </div>
          <div className="small muted"><span className="dot blue" />fuzzy · <span className="dot orange" />exact · matching accuracy</div>
          <button type="button" className="btn go" onClick={() => go("rq1")}>See results →</button>
        </div>
        <div className="card qcard">
          <div className="small muted">Question 2</div>
          <div className="q">Can smaller fingerprints protect privacy without hurting accuracy?</div>
          <div><Verdict status="partly" text="Depends on the attacker" /></div>
          <div className="pair">
            <div><span>Text-piece attacker (precision)</span><b>{c(1024, 4).attacker.toFixed(2)} → {c(256, 2).attacker.toFixed(2)}</b></div>
            <div><span>Dictionary attacker (identified)</span><b>{d1("bloom_1024_4").toFixed(3)} → {d1("bloom_256_2").toFixed(3)}</b></div>
          </div>
          <div className="small muted">(1024,4) → (256,2) · key holder · 15% typos · exact hash: 1.000 identified</div>
          <button type="button" className="btn go" onClick={() => go("rq2")}>See results →</button>
        </div>
      </section>
      <p className="small muted center" style={{ marginTop: "1.4rem" }}>
        Tested on two datasets: supply-chain shipments (main) and FDA drug products (check). Figures above: supply chain.
      </p>
    </>
  );
}

export function About({ data }) {
  const nd1 = data.rq1.datasets[1], nd2 = data.rq2.datasets[1];
  const steps = [
    ["Real records", "Product records with known true matches."],
    ["Add typos", "1–2 spelling errors in 5%, 15% or 30% of records."],
    ["Fingerprint", "Each record becomes an encrypted fingerprint."],
    ["Match", "The supervisor's Algorithm 1 groups matching records."],
  ];
  const notes = [
    "Results are a careful re-check, done after the first results were seen.",
    "Few test rounds (5–10). The corrected test is an approximation, so small differences cannot be confirmed.",
    "“Not confirmed” does not mean “no difference”.",
    `The FDA samples differ: ${nd1.records.toLocaleString()} records (Q1) vs ${nd2.records.toLocaleString()} (Q2); their accuracy is not comparable.`,
    "Q1 FDA used a different test than the replication plan pre-specified (corrected t-test, not Wilcoxon over four levels).",
    "Q2 hypothesis wording is pending supervisor confirmation.",
    "Typos were artificial. Storage was simulated; no blockchain step was tested.",
  ];
  const terms = ["accuracy", "fuzzy", "exact", "bloom", "attacker", "dictionary", "rounds"];
  const names = { accuracy: "Matching accuracy", fuzzy: "Fuzzy matching", exact: "Exact matching", bloom: "Fingerprint", attacker: "Text-piece attacker", dictionary: "Dictionary attacker", rounds: "Test rounds" };
  return (
    <>
      <section className="page-head"><div className="kicker">About</div><h1>How we tested</h1></section>
      <section className="steps">
        {steps.map(([t, d], i) => <div className="step" key={t}><div className="n">{i + 1}</div><h3>{t}</h3><p className="small muted">{d}</p></div>)}
      </section>
      <section className="grid2" style={{ alignItems: "start" }}>
        <div className="card">
          <h2>Keep in mind</h2>
          <ul className="plain small">{notes.map((n) => <li key={n}>{n}</li>)}</ul>
        </div>
        <div className="card">
          <h2>Key terms</h2>
          <dl className="glossary small">{terms.map((k) => (<React.Fragment key={k}><dt>{names[k]}</dt><dd>{GLOSSARY[k]}</dd></React.Fragment>))}</dl>
        </div>
      </section>
    </>
  );
}
