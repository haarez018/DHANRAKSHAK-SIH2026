import React, { useEffect, useState, useCallback } from "react";
import { api } from "./api.js";
import MapView from "./components/MapView.jsx";
import ComplaintInput from "./components/ComplaintInput.jsx";
import ChainPanel from "./components/ChainPanel.jsx";
import BriefModal from "./components/BriefModal.jsx";
import LedgerModal from "./components/LedgerModal.jsx";
import FilterBar from "./components/FilterBar.jsx";
import { riskColor } from "./risk.js";

const NO_FILTERS = { fraud_type: "all", time_window: "all", state: "all", city: "all" };

export default function App() {
  const [clusters, setClusters] = useState([]);
  const [chains, setChains] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [briefId, setBriefId] = useState(null);
  const [ledgerOpen, setLedgerOpen] = useState(false);
  const [status, setStatus] = useState(null); // {kind, msg}
  const [count, setCount] = useState(0);
  const [totalBefore, setTotalBefore] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [filters, setFilters] = useState(NO_FILTERS);
  const [options, setOptions] = useState(null);

  const selected = clusters.find((c) => c.cluster_id === selectedId) || null;
  const filtersActive =
    filters.fraud_type !== "all" || filters.time_window !== "all" || filters.state !== "all";

  useEffect(() => {
    api.filterOptions().then(setOptions).catch(() => {});
  }, []);

  const runAnalyze = useCallback(async (f, busyMsg) => {
    setStatus({ kind: "busy", msg: busyMsg || "Analyzing…" });
    try {
      const res = await api.analyze(f);
      setClusters(res.clusters);
      setChains(res.chains);
      setCount(res.count);
      setTotalBefore(res.total_before_filter ?? res.count);
      setSelectedId(null);
      setStatus(null);
    } catch (e) {
      setStatus({ kind: "error", msg: e.message });
    }
  }, []);

  const loadDemo = useCallback(async () => {
    setStatus({ kind: "busy", msg: "Ingesting synthetic complaints…" });
    try {
      const ing = await api.ingestSynthetic();
      setFilters(NO_FILTERS);
      setLoaded(true);
      await runAnalyze(NO_FILTERS, `Analyzing ${ing.ingested} complaints…`);
    } catch (e) {
      setStatus({ kind: "error", msg: e.message });
    }
  }, [runAnalyze]);

  const onFilterChange = useCallback(
    (next) => {
      setFilters(next);
      if (loaded) runAnalyze(next, "Recomputing on filtered subset…");
    },
    [loaded, runAnalyze]
  );

  const clearFilters = useCallback(() => {
    setFilters(NO_FILTERS);
    if (loaded) runAnalyze(NO_FILTERS, "Recomputing…");
  }, [loaded, runAnalyze]);

  const reset = useCallback(async () => {
    setStatus({ kind: "busy", msg: "Resetting…" });
    try {
      await api.reset();
      setClusters([]);
      setChains([]);
      setCount(0);
      setTotalBefore(0);
      setLoaded(false);
      setFilters(NO_FILTERS);
      setSelectedId(null);
      setStatus(null);
    } catch (e) {
      setStatus({ kind: "error", msg: e.message });
    }
  }, []);

  const submitComplaint = useCallback(
    async (text) => {
      await api.submitComplaint(text);
      await runAnalyze(filters);
    },
    [runAnalyze, filters]
  );

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === "Escape") {
        if (ledgerOpen) setLedgerOpen(false);
        else if (briefId != null) setBriefId(null);
        else if (selectedId != null) setSelectedId(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [briefId, selectedId, ledgerOpen]);

  return (
    <div className="app">
      <header className="topbar">
        <span className="brand">
          <span className="glyph">◆</span> DHANRAKSHAK
        </span>
        <span className="brand-sub">Cyber-cell complaint intelligence · National</span>
        <button
          className="btn btn-ghost topbar-btn"
          onClick={() => setLedgerOpen(true)}
          title="Tamper-evident audit ledger of issued briefs"
        >
          ⛓ Ledger
        </button>
        <span className="synthetic-badge" title="All data shown is synthetic (SPEC §2)">
          SYNTHETIC DEMO DATA
        </span>
      </header>

      <aside className="sidebar">
        <ComplaintInput
          onLoadDemo={loadDemo}
          onReset={reset}
          onSubmit={submitComplaint}
          hasData={loaded}
        />
        <div className="section" style={{ flex: 1 }}>
          <h2>
            Ranked clusters {clusters.length > 0 ? `· ${clusters.length}` : ""}
          </h2>
          {loaded && (
            <div className="subtle-count">
              {filtersActive
                ? `${count} of ${totalBefore} complaints match`
                : `${count} complaints`}
            </div>
          )}
          {clusters.length === 0 ? (
            <div className="empty">
              {!loaded
                ? "No analysis yet. Load the synthetic demo data to light up the map."
                : count > 0
                ? `${count} complaint${count === 1 ? "" : "s"} match, but too few to form a geographic cluster.`
                : "No complaints match these filters."}
            </div>
          ) : (
            <div className="cluster-list">
              {clusters.map((c) => (
                <button
                  key={c.cluster_id}
                  className={`cluster-row ${c.cluster_id === selectedId ? "active" : ""}`}
                  onClick={() => setSelectedId(c.cluster_id)}
                >
                  <span className="cluster-rank">#{c.cluster_id}</span>
                  <span>
                    <div className="cluster-name">{c.area_name}</div>
                    <div className="cluster-meta">
                      {c.member_count} complaints · {c.chain_ids.length} ring
                      {c.chain_ids.length === 1 ? "" : "s"}
                    </div>
                  </span>
                  <span
                    className="score-chip"
                    style={{ background: riskColor(c.activity_score) }}
                  >
                    {c.activity_score.toFixed(2)}
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
      </aside>

      <main className="stage">
        {loaded && (
          <FilterBar
            options={options}
            filters={filters}
            onChange={onFilterChange}
            onClear={clearFilters}
            disabled={status?.kind === "busy"}
          />
        )}
        <MapView clusters={clusters} selectedId={selectedId} onSelect={setSelectedId} />
        {status && (
          <div className="overlay-status" role="status" aria-live="polite">
            <div className="status-card">
              {status.kind === "busy" && <div className="spinner" />}
              <div className={status.kind === "error" ? "error" : ""}>{status.msg}</div>
              {status.kind === "error" && (
                <button className="btn" style={{ marginTop: 12 }} onClick={() => setStatus(null)}>
                  Dismiss
                </button>
              )}
            </div>
          </div>
        )}

        <ChainPanel
          cluster={selected}
          chains={chains}
          onClose={() => setSelectedId(null)}
          onBrief={() => selected && setBriefId(selected.cluster_id)}
        />
      </main>

      {briefId != null && (
        <BriefModal clusterId={briefId} onClose={() => setBriefId(null)} />
      )}

      {ledgerOpen && <LedgerModal onClose={() => setLedgerOpen(false)} />}
    </div>
  );
}
