import React from "react";

const FRAUD_LABELS = {
  all: "All crime types",
  digital_arrest: "Digital arrest",
  upi_fraud: "UPI / bill fraud",
  investment_scam: "Investment scam",
  fake_trading_app: "Fake trading app",
  loan_app: "Loan app",
  otp_scam: "OTP scam",
  kyc_fraud: "KYC fraud",
  job_scam: "Job scam",
  other: "Other",
};

const TIME_LABELS = {
  all: "All time (72h)",
  "6h": "Last 6 hours",
  "24h": "Last 24 hours",
  "48h": "Last 48 hours",
  "72h": "Last 72 hours",
};

export default function FilterBar({ options, filters, onChange, onClear, disabled }) {
  const set = (k) => (e) => onChange({ ...filters, [k]: e.target.value });

  const active =
    (filters.fraud_type && filters.fraud_type !== "all") ||
    (filters.time_window && filters.time_window !== "all") ||
    (filters.state && filters.state !== "all");

  const cities =
    filters.state && filters.state !== "all" && options?.cities_by_state
      ? options.cities_by_state[filters.state] || []
      : [];

  return (
    <div className="filterbar">
      <span className="filterbar-label">Drill-down</span>

      <select value={filters.fraud_type || "all"} onChange={set("fraud_type")} disabled={disabled}
              aria-label="Crime category">
        {(options?.fraud_types || []).concat().length
          ? ["all", ...(options.fraud_types || [])].map((t) => (
              <option key={t} value={t}>{FRAUD_LABELS[t] || t}</option>
            ))
          : <option value="all">All crime types</option>}
      </select>

      <select value={filters.time_window || "all"} onChange={set("time_window")} disabled={disabled}
              aria-label="Time window">
        {["all", "6h", "24h", "48h", "72h"].map((t) => (
          <option key={t} value={t}>{TIME_LABELS[t]}</option>
        ))}
      </select>

      <select value={filters.state || "all"} onChange={(e) => onChange({ ...filters, state: e.target.value, city: "all" })}
              disabled={disabled} aria-label="State">
        <option value="all">All states</option>
        {(options?.states || []).map((s) => (
          <option key={s} value={s}>{s}</option>
        ))}
      </select>

      {cities.length > 1 && (
        <select value={filters.city || "all"} onChange={set("city")} disabled={disabled} aria-label="City">
          <option value="all">All cities</option>
          {cities.map((c) => (
            <option key={c} value={c}>{c}</option>
          ))}
        </select>
      )}

      {active && (
        <button className="filter-clear" onClick={onClear} disabled={disabled}>
          Clear filters ✕
        </button>
      )}
    </div>
  );
}
