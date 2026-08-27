import React, { useState } from "react";
import { api } from "../api.js";

const RECIPIENTS = ["LEA", "Bank", "I4C"];
const CHANNELS = ["SMS", "Email", "API", "Dashboard"];

function toggle(list, v) {
  return list.includes(v) ? list.filter((x) => x !== v) : [...list, v];
}

function PayloadPreview({ d }) {
  const p = d.payload;
  if (d.channel === "SMS") return <pre className="dispatch-sms">{p}</pre>;
  if (d.channel === "Email")
    return (
      <div>
        <div className="dispatch-subject">{p.subject}</div>
        <pre className="dispatch-body">{p.body_markdown}</pre>
      </div>
    );
  return <pre className="dispatch-body">{JSON.stringify(p, null, 2)}</pre>;
}

export default function DispatchModal({ zoneId, zoneName, onClose, onDispatched }) {
  const [recipients, setRecipients] = useState(["LEA", "Bank", "I4C"]);
  const [channels, setChannels] = useState(["SMS", "Email"]);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);

  const dispatch = async () => {
    setBusy(true);
    setErr(null);
    try {
      const r = await api.dispatchAlert(zoneId, recipients, channels);
      setResult(r);
      onDispatched && onDispatched();
    } catch (e) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-scrim" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Dispatch alert">
        <div className="modal-head">
          <h2>Dispatch alert · Zone Z{zoneId} {zoneName}</h2>
          <button className="close" style={{ marginLeft: "auto" }} onClick={onClose} aria-label="Close">×</button>
        </div>
        <div className="modal-body">
          <div className="sim-banner">⚠️ SIMULATED DISPATCH — live SMS/email/API gateways are deployment integration points. No message is actually sent.</div>

          <div className="dispatch-row">
            <span className="dispatch-label">Recipients</span>
            <div className="chip-row">
              {RECIPIENTS.map((r) => (
                <button key={r} className={`chip ${recipients.includes(r) ? "on" : ""}`}
                        onClick={() => setRecipients(toggle(recipients, r))}>{r}</button>
              ))}
            </div>
          </div>
          <div className="dispatch-row">
            <span className="dispatch-label">Channels</span>
            <div className="chip-row">
              {CHANNELS.map((c) => (
                <button key={c} className={`chip ${channels.includes(c) ? "on" : ""}`}
                        onClick={() => setChannels(toggle(channels, c))}>{c}</button>
              ))}
            </div>
          </div>

          {err && <div className="error" style={{ marginTop: 10 }}>{err}</div>}

          {result && (
            <div className="dispatch-result">
              <div className="dispatch-ok">
                ✓ {result.dispatches.length} alerts routed (simulated) · logged as ledger block #{result.ledger_block_index}
              </div>
              {result.dispatches.map((d) => (
                <div key={d.dispatch_id} className="dispatch-card">
                  <div className="dispatch-card-head">
                    <span className="dispatch-badge">{d.recipient_type}</span>
                    <span className="dispatch-badge alt">{d.channel}</span>
                    <span className="dispatch-to">{d.recipient}</span>
                    <span className="dispatch-sim">simulated (not sent)</span>
                  </div>
                  <PayloadPreview d={d} />
                </div>
              ))}
            </div>
          )}
        </div>
        <div className="modal-foot">
          <button className="btn" onClick={onClose}>Close</button>
          <button className="btn btn-primary" onClick={dispatch}
                  disabled={busy || !recipients.length || !channels.length}>
            {busy ? "Routing…" : result ? "Dispatch again" : "Preview + dispatch"}
          </button>
        </div>
      </div>
    </div>
  );
}
