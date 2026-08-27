import React from "react";

const inr = (n) => "₹" + Math.round(n || 0).toLocaleString("en-IN");

export default function CashoutPanel({ cashout }) {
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
              <div key={z.zone_id} className="cluster-row" style={{ cursor: "default" }}>
                <span className="cluster-rank">Z{z.zone_id}</span>
                <span>
                  <div className="cluster-name">{z.area_name}</div>
                  <div className="cluster-meta">
                    {z.complaint_count} mule cash-outs · rings {z.ring_ids.join(", ")} ·{" "}
                    {inr(z.total_amount)}
                  </div>
                </span>
                <span className="score-chip" style={{ background: "#f0a726", color: "#0b0f14" }}>
                  {z.watch_score.toFixed(2)}
                </span>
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
