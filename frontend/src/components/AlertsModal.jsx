import React, { useEffect, useState } from "react";
import { api } from "../api.js";

export default function AlertsModal({ onClose }) {
  const [log, setLog] = useState(null);
  const [err, setErr] = useState(null);

  useEffect(() => {
    api.alerts().then(setLog).catch((e) => setErr(e.message));
  }, []);

  const dispatches = log?.dispatches || [];

  return (
    <div className="modal-scrim" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Dispatch log">
        <div className="modal-head">
          <h2>🔔 Dispatch log · {dispatches.length}</h2>
          <button className="close" style={{ marginLeft: "auto" }} onClick={onClose} aria-label="Close">×</button>
        </div>
        <div className="modal-body">
          <div className="sim-banner">⚠️ SIMULATED DISPATCH — these are routed, formatted alerts; no live SMS/email was sent.</div>
          {err && <div className="error">{err}</div>}
          {dispatches.length === 0 ? (
            <div className="empty">No alerts dispatched yet. Open a cash-out zone and click “Dispatch alert”.</div>
          ) : (
            <div className="alerts-feed">
              {dispatches.map((d) => (
                <div key={d.dispatch_id} className="alert-row">
                  <span className={`sev sev-${(d.severity || "").toLowerCase()}`}>{d.severity}</span>
                  <span className="dispatch-badge">{d.recipient_type}</span>
                  <span className="dispatch-badge alt">{d.channel}</span>
                  <span className="alert-to">{d.recipient}</span>
                  <span className="alert-ts">{new Date(d.timestamp).toLocaleTimeString()}</span>
                  <span className="dispatch-sim">not sent</span>
                </div>
              ))}
            </div>
          )}
        </div>
        <div className="modal-foot">
          <button className="btn btn-primary" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  );
}
