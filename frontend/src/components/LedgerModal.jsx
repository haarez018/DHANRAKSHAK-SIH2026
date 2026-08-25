import React, { useEffect, useState, useCallback } from "react";
import { api } from "../api.js";

const short = (h) => (h ? h.slice(0, 10) + "…" : "—");

export default function LedgerModal({ onClose }) {
  const [blocks, setBlocks] = useState([]);
  const [status, setStatus] = useState(null); // verify_chain result
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);

  const refresh = useCallback(async () => {
    setErr(null);
    try {
      const [led, ver] = await Promise.all([api.ledger(), api.ledgerVerify()]);
      setBlocks(led.blocks);
      setStatus(ver);
    } catch (e) {
      setErr(e.message);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const verify = async () => {
    setBusy(true);
    try {
      setStatus(await api.ledgerVerify());
    } catch (e) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  const tamper = async () => {
    setBusy(true);
    setErr(null);
    try {
      // Tamper the first real (non-genesis) block if present.
      const target = blocks.find((b) => b.index > 0);
      if (!target) {
        setErr("Issue at least one brief first (nothing to tamper).");
        return;
      }
      await api.simulateTamper(target.index);
      await refresh();
    } catch (e) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  const restore = async () => {
    setBusy(true);
    try {
      await api.ledgerReset();
      await refresh();
    } catch (e) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  const valid = status?.valid;
  const brokenIndex = status?.broken_index;

  return (
    <div className="modal-scrim" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Audit ledger">
        <div className="modal-head">
          <h2>⛓ Integrity ledger</h2>
          <button className="close" style={{ marginLeft: "auto" }} onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>

        <div className="modal-body">
          <p style={{ marginTop: 0, fontSize: 12, color: "var(--ink-faint)" }}>
            Hash-chained, tamper-evident record of <strong style={{ color: "var(--ink-dim)" }}>issued</strong> briefs.
            Each block commits to the previous block's hash — altering any past
            record breaks the chain. Permissioned single-authority ledger, not a
            distributed blockchain.
          </p>

          {/* Status banner — the hero of the demo */}
          {status && (
            <div
              className="ledger-status"
              style={{
                background: valid ? "#0f2a17" : "#2e1214",
                borderColor: valid ? "#1f6f37" : "#a02a2a",
                color: valid ? "#7ee29a" : "#ff9b91",
              }}
              role="status"
              aria-live="polite"
            >
              {valid ? (
                <>✓ Chain intact — {blocks.length} block{blocks.length === 1 ? "" : "s"}, no tampering detected.</>
              ) : (
                <>✗ TAMPERING DETECTED — integrity broken at block #{brokenIndex}. {status.reason}</>
              )}
            </div>
          )}

          {err && <div className="error" style={{ marginBottom: 10 }}>{err}</div>}

          {/* Chain */}
          <div className="ledger-chain">
            {blocks.length === 0 && (
              <div className="empty">
                Ledger empty. Open a cluster brief and click “Issue + record” to add a block.
              </div>
            )}
            {blocks.map((b) => {
              const broken = !valid && brokenIndex != null && b.index >= brokenIndex && b.index > 0;
              return (
                <div
                  key={b.index}
                  className="ledger-block"
                  style={{
                    borderLeftColor: b.index === 0 ? "var(--ink-faint)" : broken ? "#ef3b2d" : "#1f6f37",
                    opacity: broken ? 1 : 0.98,
                  }}
                >
                  <div className="lb-top">
                    <span className="lb-index">#{b.index}</span>
                    <span className="lb-summary">
                      {b.index === 0 ? "genesis block" : b.payload_summary}
                    </span>
                    {broken && <span className="lb-flag">altered ✗</span>}
                  </div>
                  <div className="lb-hashes">
                    <span>prev {short(b.prev_hash)}</span>
                    <span>→</span>
                    <span>hash {short(b.block_hash)}</span>
                    {b.chain_ids?.length > 0 && (
                      <span className="lb-rings">rings {b.chain_ids.join(", ")}</span>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <div className="modal-foot" style={{ justifyContent: "space-between" }}>
          <div className="btn-row" style={{ flex: "unset" }}>
            <button className="btn" onClick={verify} disabled={busy}>
              Verify integrity
            </button>
            <button
              className="btn"
              onClick={tamper}
              disabled={busy || blocks.filter((b) => b.index > 0).length === 0}
              title="Demo: simulate an attacker altering an issued brief"
              style={{ borderColor: "#a02a2a", color: "#ff9b91" }}
            >
              Simulate tamper
            </button>
            <button className="btn" onClick={restore} disabled={busy}>
              Restore clean
            </button>
          </div>
          <button className="btn btn-primary" onClick={onClose}>
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
