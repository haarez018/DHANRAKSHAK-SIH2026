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

function qs(filters) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(filters || {})) {
    if (v && v !== "all") p.set(k, v);
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}

export const api = {
  health: () => req("/health"),
  ingestSynthetic: () => req("/ingest/synthetic", { method: "POST" }),
  analyze: (filters) => req(`/analyze${qs(filters)}`, { method: "POST" }),
  predictCashout: (filters) => req(`/predict-cashout${qs(filters)}`, { method: "POST" }),
  ingestOne: (complaint) =>
    req("/ingest/one", { method: "POST", body: JSON.stringify({ complaint }) }),
  streamInit: () => req("/stream/init", { method: "POST" }),
  streamNext: () => req("/stream/next", { method: "POST" }),
  streamStatus: () => req("/stream/status"),
  filterOptions: () => req("/filter-options"),
  clusters: () => req("/clusters"),
  brief: (id) => req(`/clusters/${id}/brief`),
  reset: () => req("/reset", { method: "POST" }),
  submitComplaint: (text) =>
    req("/complaints", { method: "POST", body: JSON.stringify({ text }) }),

  // Alerts & dispatch
  dispatchAlert: (zone_id, recipients, channels) =>
    req("/alerts/dispatch", {
      method: "POST",
      body: JSON.stringify({ zone_id, recipients, channels }),
    }),
  alerts: () => req("/alerts"),

  // Audit ledger
  issueBrief: (id) => req(`/clusters/${id}/issue-brief`, { method: "POST" }),
  ledger: () => req("/ledger"),
  ledgerVerify: () => req("/ledger/verify"),
  simulateTamper: (index) =>
    req(`/ledger/demo/simulate-tamper?index=${index}`, { method: "POST" }),
  ledgerReset: () => req("/ledger/reset", { method: "POST" }),
};
