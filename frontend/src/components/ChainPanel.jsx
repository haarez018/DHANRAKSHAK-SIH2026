import React from "react";
import { riskColor } from "../risk.js";

const inr = (n) => "₹" + Math.round(n || 0).toLocaleString("en-IN");

// The three-component "why flagged" bars. Each shows raw value, and the
// weighted contribution is implied by fill colour + the numbers.
function WhyBars({ breakdown }) {
  const parts = [
    { key: "recency", color: "#ef3b2d" },
    { key: "size", color: "#38bdf8" },
    { key: "linkage", color: "#d9822b" },
  ];
  return (
    <div className="why">
      {parts.map(({ key, color }) => {
        const p = breakdown[key];
        return (
          <div className="why-row" key={key}>
            <span className="why-label">{key}</span>
            <span className="why-track">
              <span
                className="why-fill"
                style={{ width: `${Math.round(p.raw * 100)}%`, background: color }}
              />
            </span>
            <span className="why-num">
              {p.raw.toFixed(2)} × {p.weight} = {p.weighted.toFixed(3)}
            </span>
          </div>
        );
      })}
    </div>
  );
}

export default function ChainPanel({ cluster, chains, onClose, onBrief }) {
  if (!cluster) return <aside className="detail hidden" aria-hidden="true" />;

  const b = cluster.score_breakdown;
  // Resolve chain_ids -> chain objects. NEVER collapse: one card per chain.
  const rings = cluster.chain_ids
    .map((id) => chains.find((ch) => ch.chain_id === id))
    .filter(Boolean);

  return (
    <aside className="detail" role="dialog" aria-label={`Cluster ${cluster.area_name}`}>
      <div className="detail-head">
        <div>
          <div style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--ink-faint)" }}>
            CLUSTER #{cluster.cluster_id}
          </div>
          <h2>{cluster.area_name}</h2>
        </div>
        <button className="close" onClick={onClose} aria-label="Close panel">
          ×
        </button>
      </div>

      <div className="section">
        <div className="kv">
          <span className="k">Activity score</span>
          <span
            className="v"
            style={{ color: riskColor(cluster.activity_score), fontWeight: 700 }}
          >
            {cluster.activity_score.toFixed(2)} / 1.00
          </span>
        </div>
        <div className="kv">
          <span className="k">Complaints</span>
          <span className="v">{cluster.member_count}</span>
        </div>
        <div className="kv">
          <span className="k">Total at risk</span>
          <span className="v">{inr(cluster.total_amount)}</span>
        </div>
        <div className="kv">
          <span className="k">Linked / total</span>
          <span className="v">
            {b.linked_members}/{b.total_members}
          </span>
        </div>
      </div>

      <div className="section">
        <h2>Why flagged</h2>
        <WhyBars breakdown={b} />
        <div className="formula">{b.formula}</div>
        <div style={{ fontSize: 11, color: "var(--ink-faint)", marginTop: 8 }}>
          Transparent recency × size × linkage score — not a prediction.
        </div>
      </div>

      <div className="section">
        <h2>
          Linked fraud {rings.length === 1 ? "ring" : "rings"} · {rings.length}
        </h2>
        {rings.length > 1 && (
          <div className="rings-note">
            <strong>{rings.length} distinct rings</strong> co-located here — different
            mule identifiers, kept separate by exact-match linking. Not one operation.
          </div>
        )}
        {rings.length === 0 && (
          <div className="empty" style={{ padding: "6px 0" }}>
            No shared-mule ring — complaints here are currently unlinked (low linkage).
          </div>
        )}
        {rings.map((ring) => (
          <div className="ring" key={ring.chain_id}>
            <div className="ring-head">
              <span className="ring-id">Ring #{ring.chain_id}</span>
              <span className="ring-meta">
                {ring.member_count} complaints · {inr(ring.total_amount)}
              </span>
            </div>
            <div>
              {ring.shared_identifiers.map((mid) => (
                <span className="mule" key={mid}>
                  {mid}
                </span>
              ))}
            </div>
          </div>
        ))}
      </div>

      <div className="section">
        <button className="btn btn-primary" style={{ width: "100%" }} onClick={onBrief}>
          Generate brief
        </button>
      </div>
    </aside>
  );
}
