import React from "react";
import raw from "./data/ui_data.json";
import { ErrorBoundary, Footer } from "./components.jsx";
import { validate } from "./lib.js";
import { About, Home } from "./pages.jsx";
import RQ1 from "./RQ1.jsx";
import RQ2 from "./RQ2.jsx";

const PAGES = [["home", "Overview"], ["rq1", "Q1 · Typos"], ["rq2", "Q2 · Privacy"], ["about", "About"]];

function usePage() {
  const read = () => (PAGES.some(([k]) => `#${k}` === window.location.hash) ? window.location.hash.slice(1) : "home");
  const [page, setPage] = React.useState(read);
  React.useEffect(() => { const f = () => setPage(read()); window.addEventListener("hashchange", f); return () => window.removeEventListener("hashchange", f); }, []);
  const go = (k) => { window.location.hash = k; window.scrollTo(0, 0); };
  return [page, go];
}

function Content({ page, go }) {
  const data = validate(raw);
  const view = { home: <Home data={data} go={go} />, rq1: <RQ1 data={data} />, rq2: <RQ2 data={data} />, about: <About data={data} /> }[page];
  return (<><main id="main">{view}</main><Footer meta={data.meta} /></>);
}

export default function App() {
  const [page, go] = usePage();
  return (
    <div className="app">
      <header className="topbar">
        <div className="topbar-inner">
          <span className="brand">Private record linkage · results</span>
          <nav className="nav" aria-label="Pages">
            {PAGES.map(([k, label]) => <button key={k} type="button" aria-current={page === k ? "page" : undefined} onClick={() => go(k)}>{label}</button>)}
          </nav>
        </div>
      </header>
      <ErrorBoundary><Content page={page} go={go} /></ErrorBoundary>
    </div>
  );
}
