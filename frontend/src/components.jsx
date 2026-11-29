import React from "react";

const VERDICT = { yes: ["✓", "Yes"], partly: ["~", "Partly"], no: ["✗", "No"] };

/** Verdict chip: icon + word, never colour alone. `text` overrides the default word. */
export function Verdict({ status, text }) {
  const [icon, word] = VERDICT[status] || ["?", status];
  return <span className={`verdict ${status}`}><span aria-hidden="true">{icon}</span>{text || word}</span>;
}

export function Answer({ status, verdict, children }) {
  return <div className="answer" role="note"><Verdict status={status} text={verdict} /><p>{children}</p></div>;
}

export function Segmented({ label, options, value, onChange }) {
  return (
    <div role="group" aria-label={label}>
      <span className="seg-label">{label}</span>
      <span className="seg">
        {options.map((o) => (
          <button key={String(o.value)} type="button" aria-pressed={o.value === value} onClick={() => onChange(o.value)}>{o.label}</button>
        ))}
      </span>
    </div>
  );
}

export const SHORT = { supply_chain: "Supply chain", fda_ndc: "FDA drugs" };

export function DatasetSwitch({ datasets, value, onChange }) {
  return (
    <Segmented label="Data" value={value} onChange={onChange}
               options={datasets.map((d) => ({ value: d.key, label: `${SHORT[d.key] || d.label}${d.role.startsWith("Primary") ? " (main)" : ""}` }))} />
  );
}

export function TipBox({ active, payload, label, unit = "%" }) {
  if (!active || !payload || !payload.length) return null;
  return (
    <div className="tip-box">
      {label != null && <div style={{ fontWeight: 600, marginBottom: "0.2rem" }}>{label}</div>}
      {payload.map((p) => (
        <div key={p.dataKey}><span className="dot" style={{ background: p.color || p.payload.fill }} />{p.name}: <b>{p.value}{unit}</b></div>
      ))}
    </div>
  );
}

export class ErrorBoundary extends React.Component {
  constructor(props) { super(props); this.state = { error: null }; }
  static getDerivedStateFromError(error) { return { error }; }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="card error" role="alert">
        <h2>The results could not be shown</h2>
        <p>{String(this.state.error.message || this.state.error)}</p>
        <p className="muted">Re-run the export script, then reload.</p>
      </div>
    );
  }
}

function Superseded() {
  return <a className="tag-superseded" href="reports/ERRATA.md" download>Superseded - contains withdrawn claims; see ERRATA</a>;
}

export function Footer({ meta }) {
  return (
    <footer>
      <div className="inner">
        <span>Current:</span>
        <a href="reports/FINAL_RQ1_RQ2_SUMMARY.md" download>Final summary</a>
        <a href="reports/ERRATA.md" download>Errata</a>
        <span style={{ marginLeft: "0.8rem" }}>Historical:</span>
        <a href="reports/REPORT_RQ1_v3_revision1.md" download>RQ1 supply chain</a><span className="tag-hist">Historical record</span>
        <a href="reports/REPORT_RQ1_NDC.md" download>RQ1 FDA</a><Superseded />
        <a href="reports/REPORT_RQ2.md" download>RQ2</a><Superseded />
        <span style={{ marginLeft: "auto" }}>{meta.consistency.checked} numbers checked · {meta.consistency.mismatches} mismatches · {meta.generated}</span>
      </div>
    </footer>
  );
}
