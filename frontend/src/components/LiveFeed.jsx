import React, { useEffect, useRef, useState } from "react";
import { api } from "../api.js";

// Live-feed demo: plays synthetic complaints one at a time so the map updates
// in real time. Shows the REAL measured actionable lag per complaint.
export default function LiveFeed({ onUpdate, onStart, disabled }) {
  const [running, setRunning] = useState(false);
  const [speed, setSpeed] = useState(4); // complaints per second
  const [progress, setProgress] = useState({ index: 0, total: 0 });
  const [lastLag, setLastLag] = useState(null);
  const [joinFlash, setJoinFlash] = useState(null);
  const timer = useRef(null);
  const busy = useRef(false);

  const stop = () => {
    setRunning(false);
    if (timer.current) {
      clearInterval(timer.current);
      timer.current = null;
    }
  };

  useEffect(() => () => stop(), []);

  const tick = async () => {
    if (busy.current) return; // don't overlap requests
    busy.current = true;
    try {
      const r = await api.streamNext();
      if (r.done) {
        stop();
        return;
      }
      setProgress({ index: r.index, total: r.total });
      setLastLag(r.lag_ms);
      if (r.joined_ring) {
        setJoinFlash(
          `↳ joined ring #${r.joined_ring.chain_id} (now ${r.joined_ring.member_count})`
        );
      } else {
        setJoinFlash(null);
      }
      onUpdate(r);
    } catch (e) {
      stop();
    } finally {
      busy.current = false;
    }
  };

  const start = async () => {
    setLastLag(null);
    setJoinFlash(null);
    onStart?.();
    await api.streamInit();
    setProgress({ index: 0, total: 0 });
    setRunning(true);
  };

  // (re)start the interval when running or speed changes
  useEffect(() => {
    if (!running) return;
    if (timer.current) clearInterval(timer.current);
    timer.current = setInterval(tick, Math.max(120, 1000 / speed));
    return () => timer.current && clearInterval(timer.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running, speed]);

  const pct = progress.total ? Math.round((progress.index / progress.total) * 100) : 0;

  return (
    <div className="section">
      <h2>Live feed · real-time ingestion</h2>
      <div className="btn-row" style={{ marginBottom: 8 }}>
        {!running ? (
          <button className="btn btn-primary" onClick={start} disabled={disabled}>
            ▶ Start live feed
          </button>
        ) : (
          <button className="btn" onClick={stop}>
            ⏸ Stop
          </button>
        )}
      </div>
      <label className="live-speed">
        Speed: {speed}/s
        <input
          type="range"
          min="1"
          max="12"
          value={speed}
          onChange={(e) => setSpeed(Number(e.target.value))}
        />
      </label>

      {progress.total > 0 && (
        <div className="live-progress">
          <div className="live-bar">
            <div className="live-bar-fill" style={{ width: `${pct}%` }} />
          </div>
          <div className="live-meta">
            {progress.index} / {progress.total} complaints streamed
          </div>
        </div>
      )}

      {lastLag != null && (
        <div className="live-lag" role="status" aria-live="polite">
          Last complaint processed in <strong>{lastLag} ms</strong>
          <span className="live-lag-sub"> · measured, full recompute</span>
          {joinFlash && <div className="live-join">{joinFlash}</div>}
        </div>
      )}
    </div>
  );
}
