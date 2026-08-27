import React, { useState } from "react";

const inr = (n) => "₹" + Math.round(n || 0).toLocaleString("en-IN");

function ForecastBlock({ f }) {
  const [open, setOpen] = useState(false);
  const b = f.breakdown;
  const parts = [
    { key: "spatial", color: "#38bdf8" },
    { key: "temporal", color: "#f0a726" },
    { key: "recency", color: "#ef3b2d" },
  ];
  return (
    <div className="forecast">
      <div className="forecast-head">
        <span className="forecast-like">{f.likelihood_pct}%</span>
        <span className="forecast-win">
          likelihood · predicted window <strong>{f.predicted_window}</strong>
        </span>
      </div>
      <button className="forecast-toggle" onClick={() => setOpen(!open)}>
        {open ? "▾ hide" : "▸ how is this computed?"}
      </button>
      {open && (
        <div className="forecast-detail">
          {parts.map(({ key, color }) => (
            <div className="why-row" key={key}>
              <span className="why-label">{key}</span>
              <span className="why-track">
                <span
                  className="why-fill"
                  style={{ width: `${Math.round(b[key].raw * 100)}%`, background: color }}
                />
              </span>
              <span className="why-num">
                {b[key].raw.toFixed(2)} × {b[key].weight} = {b[key].weighted.toFixed(3)}
              </span>
            </div>
          ))}
          <div className="formula">{b.formula}</div>
          <div className="forecast-note">{b.note}</div>
        </div>
      )}
    </div>
  );
}

export default function CashoutPanel({ cashout, onDispatch }) {
  const zones = cashout?.cashout_zones || [];
  const atms = cashout?.candidate_atms || [];

  return (
    <>
      <div className="section">
        <div className="cashout-explainer">
          <strong>Inferred</strong> mule cash-out hubs and candidate ATMs to
          monitor — derived from where mule activity concentrates + ATM
          proximity. <em>Not confirmed withdrawals; the system has no
          transaction data.</em>
        </div>
      </div>

      <div className="section">
        <h2>Cash-out zones · {zones.length}</h2>
        {zones.length === 0 ? (
          <div className="empty">No inferred cash-out zones for the current view.</div>
        ) : (
          <div className="cluster-list">
            {zones.map((z) => (
              <div key={z.zone_id} className="zone-card">
                <div className="zone-head">
                  <span className="cluster-rank">Z{z.zone_id}</span>
                  <span className="cluster-name">{z.area_name}</span>
                </div>
                <div className="cluster-meta">
                  {z.complaint_count} mule cash-outs · rings {z.ring_ids.join(", ")} ·{" "}
                  {inr(z.total_amount)}
                </div>
                {z.forecast && <ForecastBlock f={z.forecast} />}
                <button
                  className="btn dispatch-btn"
                  onClick={() => onDispatch && onDispatch(z.zone_id, z.area_name)}
                >
                  🔔 Dispatch alert
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="section" style={{ flex: 1 }}>
        <h2>Candidate ATMs · monitor {atms.length}</h2>
        {atms.length === 0 ? (
          <div className="empty">No candidate ATMs near active cash-out zones.</div>
        ) : (
          <div className="atm-list">
            {atms.slice(0, 12).map((a) => (
              <div key={a.atm_id} className="atm-row">
                <span className="atm-glyph">▣</span>
                <span>
                  <div className="atm-name">{a.bank}</div>
                  <div className="atm-meta">
                    {a.area}, {a.city} · {a.distance_km}km from zone Z{a.nearest_zone_id}
                  </div>
                  <div className="atm-status">candidate — monitor</div>
                </span>
                <span className="atm-score">{a.watch_score.toFixed(2)}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  );
}
