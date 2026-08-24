import React, { useState } from "react";

export default function ComplaintInput({ onLoadDemo, onReset, onSubmit, hasData }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);

  const submit = async () => {
    if (!text.trim()) return;
    setBusy(true);
    setErr(null);
    try {
      await onSubmit(text.trim());
      setText("");
    } catch (e) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="section">
      <h2>Complaint intake</h2>
      <div className="btn-row" style={{ marginBottom: 10 }}>
        <button className="btn btn-primary" onClick={onLoadDemo}>
          Load synthetic demo data
        </button>
        <button
          className="btn btn-ghost"
          onClick={onReset}
          disabled={!hasData}
          title="Clear all stored complaints"
        >
          Reset
        </button>
      </div>

      <textarea
        placeholder="Paste a cybercrime complaint (English or Hinglish)…"
        value={text}
        onChange={(e) => setText(e.target.value)}
        aria-label="Complaint text"
      />
      <div className="btn-row" style={{ marginTop: 8 }}>
        <button className="btn" onClick={submit} disabled={busy || !text.trim()}>
          {busy ? "Extracting…" : "Extract + add complaint"}
        </button>
      </div>
      {err && (
        <div className="error" style={{ marginTop: 8 }}>
          {err}
        </div>
      )}
      <div style={{ marginTop: 8, fontSize: 11, color: "var(--ink-faint)" }}>
        Live extraction needs the LLM backend running. Demo data works offline.
      </div>
    </div>
  );
}
