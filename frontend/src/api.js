// All backend calls. Dev server proxies /api -> backend (see vite.config.js).
const BASE = import.meta.env.VITE_API_BASE || "/api";

async function req(path, options = {}) {
  const res = await fetch(BASE + path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail || detail;
    } catch {
      /* non-JSON error */
    }
    throw new Error(`${res.status}: ${detail}`);
  }
  return res.json();
}

export const api = {
  health: () => req("/health"),
  ingestSynthetic: () => req("/ingest/synthetic", { method: "POST" }),
  analyze: () => req("/analyze", { method: "POST" }),
  clusters: () => req("/clusters"),
  brief: (id) => req(`/clusters/${id}/brief`),
  reset: () => req("/reset", { method: "POST" }),
  submitComplaint: (text) =>
    req("/complaints", { method: "POST", body: JSON.stringify({ text }) }),

  // Audit ledger
  issueBrief: (id) => req(`/clusters/${id}/issue-brief`, { method: "POST" }),
  ledger: () => req("/ledger"),
  ledgerVerify: () => req("/ledger/verify"),
  simulateTamper: (index) =>
    req(`/ledger/demo/simulate-tamper?index=${index}`, { method: "POST" }),
  ledgerReset: () => req("/ledger/reset", { method: "POST" }),
};
