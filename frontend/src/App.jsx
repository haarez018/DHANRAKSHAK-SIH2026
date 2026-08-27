import React, { useEffect, useState, useCallback } from "react";
import { api, setToken } from "./api.js";
import Login from "./components/Login.jsx";
import MapView from "./components/MapView.jsx";
import ComplaintInput from "./components/ComplaintInput.jsx";
import ChainPanel from "./components/ChainPanel.jsx";
import BriefModal from "./components/BriefModal.jsx";
import LedgerModal from "./components/LedgerModal.jsx";
import FilterBar from "./components/FilterBar.jsx";
import CashoutPanel from "./components/CashoutPanel.jsx";
import LiveFeed from "./components/LiveFeed.jsx";
import DispatchModal from "./components/DispatchModal.jsx";
import AlertsModal from "./components/AlertsModal.jsx";
import { riskColor } from "./risk.js";

const NO_FILTERS = { fraud_type: "all", time_window: "all", state: "all", city: "all" };

export default function App() {
  const [auth, setAuth] = useState(null); // {username, role}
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
  const [view, setView] = useState("activity"); // "activity" | "cashout"
  const [cashout, setCashout] = useState(null);
  const [dispatchZone, setDispatchZone] = useState(null); // {id, name}
  const [alertsOpen, setAlertsOpen] = useState(false);

  const selected = clusters.find((c) => c.cluster_id === selectedId) || null;
  const filtersActive =
    filters.fraud_type !== "all" || filters.time_window !== "all" || filters.state !== "all";

  // Restore a session from a stored token, if valid.
  useEffect(() => {
    api.me()
      .then((u) => setAuth({ username: u.username, role: u.role }))
      .catch(() => setToken(null));
  }, []);

  useEffect(() => {
    if (auth) api.filterOptions().then(setOptions).catch(() => {});
  }, [auth]);

  const onLogin = useCallback((u) => {
    setAuth(u);
    // Bank role opens on the fund-freeze (cash-out) view by default.
    if (u.role === "Bank") setView("cashout");
  }, []);

  const logout = useCallback(() => {
    setToken(null);
    setAuth(null);
    setClusters([]);
    setChains([]);
    setCashout(null);
    setLoaded(false);
    setSelectedId(null);
    setView("activity");
    setFilters(NO_FILTERS);
  }, []);

  const refresh = useCallback(async (f, v, busyMsg) => {
    setStatus({ kind: "busy", msg: busyMsg || "Analyzing…" });
    try {
      if (v === "cashout") {
        const res = await api.predictCashout(f);
        setCashout(res);
      } else {
        const res = await api.analyze(f);
        setClusters(res.clusters);
        setChains(res.chains);
        setCount(res.count);
        setTotalBefore(res.total_before_filter ?? res.count);
        setSelectedId(null);
      }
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
      setView("activity");
      setLoaded(true);
      await refresh(NO_FILTERS, "activity", `Analyzing ${ing.ingested} complaints…`);
    } catch (e) {
      setStatus({ kind: "error", msg: e.message });
    }
  }, [refresh]);

  const onFilterChange = useCallback(
    (next) => {
      setFilters(next);
      if (loaded) refresh(next, view, "Recomputing on filtered subset…");
    },
    [loaded, view, refresh]
  );

  const clearFilters = useCallback(() => {
    setFilters(NO_FILTERS);
    if (loaded) refresh(NO_FILTERS, view, "Recomputing…");
  }, [loaded, view, refresh]);

  const onStreamStart = useCallback(() => {
    setFilters(NO_FILTERS);
    setLoaded(true);
    setSelectedId(null);
    setClusters([]);
    setCashout(null);
  }, []);

  const onStreamUpdate = useCallback(
    (r) => {
      setClusters(r.clusters || []);
      setCashout(r.cashout || null);
      setCount(r.total_complaints || 0);
      setTotalBefore(r.total_complaints || 0);
    },
    []
  );

  const switchView = useCallback(
    (v) => {
      if (v === view) return;
      setView(v);
      setSelectedId(null);
      if (loaded) refresh(filters, v, v === "cashout" ? "Inferring cash-out zones…" : "Analyzing…");
    },
    [view, loaded, filters, refresh]
  );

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
      setView("activity");
      setCashout(null);
      setSelectedId(null);
      setStatus(null);
    } catch (e) {
      setStatus({ kind: "error", msg: e.message });
    }
  }, []);

  const submitComplaint = useCallback(
    async (text) => {
      await api.submitComplaint(text);
      await refresh(filters, view);
    },
    [refresh, filters, view]
  );

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === "Escape") {
        if (alertsOpen) setAlertsOpen(false);
        else if (dispatchZone) setDispatchZone(null);
        else if (ledgerOpen) setLedgerOpen(false);
        else if (briefId != null) setBriefId(null);
        else if (selectedId != null) setSelectedId(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [briefId, selectedId, ledgerOpen, dispatchZone, alertsOpen]);

  if (!auth) return <Login onLogin={onLogin} />;

  const roleScope =
    auth.role === "Bank"
      ? "Fund-freeze view · Bank-routed alerts"
      : auth.role === "LEA"
      ? "Patrol view · LEA-routed alerts"
      : auth.role === "I4C"
      ? "National coordination · all alerts"
      : "Full access · all views";

  return (
    <div className="app">
      <header className="topbar">
        <span className="brand">
          <span className="glyph">◆</span> DHANRAKSHAK
        </span>
        <span className="brand-sub">Cyber-cell complaint intelligence · National</span>
        <span className="role-badge" title={roleScope}>
          {auth.role}
        </span>
        {loaded && (
          <div className="view-toggle" role="tablist" aria-label="Map view">
            <button
              role="tab"
              aria-selected={view === "activity"}
              className={`view-tab ${view === "activity" ? "active" : ""}`}
              onClick={() => switchView("activity")}
            >
              Fraud Activity
            </button>
            <button
              role="tab"
              aria-selected={view === "cashout"}
              className={`view-tab ${view === "cashout" ? "active" : ""}`}
              onClick={() => switchView("cashout")}
              title="Inferred mule cash-out zones + candidate ATMs"
            >
              Predicted Cash-Out
            </button>
          </div>
        )}
        {loaded && (
          <button
            className="btn btn-ghost topbar-btn"
            onClick={() => setAlertsOpen(true)}
            title="Simulated dispatch log (alerts routed to LEA/Bank/I4C)"
          >
            🔔 Alerts
          </button>
        )}
        <button
          className="btn btn-ghost topbar-btn"
          style={{ marginLeft: loaded ? 0 : "auto" }}
          onClick={() => setLedgerOpen(true)}
          title="Tamper-evident audit ledger of issued briefs"
        >
          ⛓ Ledger
        </button>
        <span className="synthetic-badge" title="All data shown is synthetic (SPEC §2)">
          SYNTHETIC DEMO DATA
        </span>
        <span className="logged-in" title={roleScope}>
          {auth.username} · {auth.role}
        </span>
        <button className="btn btn-ghost logout-btn" onClick={logout} title="Sign out">
          Logout
        </button>
      </header>

      <aside className="sidebar">
        <ComplaintInput
          onLoadDemo={loadDemo}
          onReset={reset}
          onSubmit={submitComplaint}
          hasData={loaded}
        />
        <LiveFeed
          onUpdate={onStreamUpdate}
          onStart={onStreamStart}
          disabled={status?.kind === "busy"}
        />
        {view === "cashout" ? (
          <CashoutPanel
            cashout={cashout}
            onDispatch={(id, name) => setDispatchZone({ id, name })}
          />
        ) : (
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
        )}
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
        <MapView
          mode={view}
          clusters={clusters}
          cashout={cashout}
          selectedId={selectedId}
          onSelect={setSelectedId}
        />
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

      {dispatchZone && (
        <DispatchModal
          zoneId={dispatchZone.id}
          zoneName={dispatchZone.name}
          onClose={() => setDispatchZone(null)}
        />
      )}

      {alertsOpen && <AlertsModal onClose={() => setAlertsOpen(false)} />}
    </div>
  );
}
