// Shared formatting, glossary and data validation for the results viewer.

export const pct = (x) => (x == null ? "—" : `${Math.round(x * 100)}%`);
export const pct1 = (x) => (x == null ? "—" : `${(x * 100).toFixed(1)}%`);
export const pts = (x) => (x == null ? "—" : `${x > 0 ? "+" : ""}${(x * 100).toFixed(1)} pts`);
export const noiseLabel = (n) => `${Math.round(n * 100)}%`;

export const GLOSSARY = {
  accuracy: "How well records of the same product are grouped together (F1 score). 100% is perfect.",
  fuzzy: "Compares fingerprints by similarity, so small typos can still match.",
  exact: "Records match only if their cleaned text is identical. One typo breaks the match.",
  bloom: "An encrypted summary of a record (Bloom filter). Shared instead of the record itself.",
  attacker: "Text-piece attacker (E2): holds the key and checks which q-gram pieces fit a fingerprint; share of accepted pieces that are correct. Lower is safer. It does not measure identification of whole values.",
  dictionary: "Dictionary attacker: holds the key and a list of whole values, encodes each one and looks for a match. Counts records identified uniquely and correctly.",
  rounds: "The test is repeated on different splits of the data. Rounds share some records.",
};

const need = (cond, msg) => { if (!cond) throw new Error(msg); };

export function validate(data) {
  need(data && data.meta && data.rq1 && data.rq2, "Results file is missing its main sections.");
  need(data.meta.consistency && data.meta.consistency.mismatches === 0, "Results file failed its consistency check.");
  for (const ds of data.rq1.datasets) need(ds.series && ds.series.fuzzy && ds.stats && ds.checks, `RQ1 data incomplete for ${ds.key}.`);
  for (const ds of data.rq2.datasets) need(ds.cells && ds.cells.length && ds.comparisons && ds.hypotheses, `RQ2 data incomplete for ${ds.key}.`);
  return data;
}

export function downloadCsv(name, columns, rows) {
  const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const text = [columns.map((c) => esc(c.label)).join(","), ...rows.map((r) => columns.map((c) => esc(r[c.key])).join(","))].join("\n");
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  const a = Object.assign(document.createElement("a"), { href: url, download: `${name}.csv` });
  document.body.appendChild(a); a.click(); a.remove(); URL.revokeObjectURL(url);
}
