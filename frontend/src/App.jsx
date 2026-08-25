import React, { useEffect, useState, useCallback } from "react";
import { api } from "./api.js";
import MapView from "./components/MapView.jsx";
import ComplaintInput from "./components/ComplaintInput.jsx";
import ChainPanel from "./components/ChainPanel.jsx";
import BriefModal from "./components/BriefModal.jsx";
import LedgerModal from "./components/LedgerModal.jsx";
import { riskColor } from "./risk.js";

export default function App() {
  const [clusters, setClusters] = useState([]);
  const [chains, setChains] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [briefId, setBriefId] = useState(null);
  const [ledgerOpen, setLedgerOpen] = useState(false);
  const [status, setStatus] = useState(null); // {kind, msg}
  const [count, setCount] = useState(0);

  const selected = clusters.find((c) => c.cluster_id === selectedId) || null;

  const loadDemo = useCallback(async () => {
    setStatus({ kind: "busy", msg: "Ingesting synthetic complaints…" });
    try {
      const ing = await api.ingestSynthetic();
      setStatus({ kind: "busy", msg: `Analyzing ${ing.ingested} complaints…` });
      const res = await api.analyze();
      setClusters(res.clusters);
      setChains(res.chains);
      setCount(res.count);
      setSelectedId(null);
      setStatus(null);
    } catch (e) {
      setStatus({ kind: "error", msg: e.message });
    }
  }, []);

  const reanalyze = useCallback(async () => {
    setStatus({ kind: "busy", msg: "Analyzing…" });
    try {
      const res = await api.analyze();
      setClusters(res.clusters);
      setChains(res.chains);
      setCount(res.count);
      setStatus(null);
    } catch (e) {
      setStatus({ kind: "error", msg: e.message });
    }
  }, []);

  const reset = useCallback(async () => {
    setStatus({ kind: "busy", msg: "Resetting…" });
    try {
      await api.reset();
      setClusters([]);
      setChains([]);
      setCount(0);
      setSelectedId(null);
      setStatus(null);
    } catch (e) {
      setStatus({ kind: "error", msg: e.message });
    }
  }, []);

  const submitComplaint = useCallback(
    async (text) => {
      await api.submitComplaint(text);
      await reanalyze();
    },
    [reanalyze]
  );

  // Esc closes the detail panel / modal.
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
        <span className="brand-sub">Cyber-cell complaint intelligence · Maharashtra</span>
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
          hasData={count > 0}
        />
        <div className="section" style={{ flex: 1 }}>
          <h2>Ranked clusters {count > 0 ? `· ${clusters.length}` : ""}</h2>
          {clusters.length === 0 ? (
            <div className="empty">
              No analysis yet. Load the synthetic demo data to light up the map.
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
        <MapView
          clusters={clusters}
          selectedId={selectedId}
          onSelect={setSelectedId}
        />
        {status && (
          <div className="overlay-status" role="status" aria-live="polite">
            <div className="status-card">
              {status.kind === "busy" && <div className="spinner" />}
              <div className={status.kind === "error" ? "error" : ""}>{status.msg}</div>
              {status.kind === "error" && (
                <button
                  className="btn"
                  style={{ marginTop: 12 }}
                  onClick={() => setStatus(null)}
                >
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
