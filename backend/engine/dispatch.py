"""Alert & dispatch engine (PS deliverable d: real-time notifications to LEA,
banks, and I4C via SMS / email / API / dashboard).

HONESTY (SPEC §2 — hard):
  - This module GENERATES dispatch-ready, correctly-formatted alerts and ROUTES
    them to the right recipient + channel. It does NOT send real SMS/email to
    real people. The actual transmit is a stubbed integration point.
  - Every alert and dispatch record is flagged is_simulated=True and carries a
    "SIMULATED DISPATCH — live gateways are deployment integration points" note.
  - The API channel is the one that can be genuinely functional: it returns the
    structured JSON alert over HTTP (a real endpoint), which is honest — that IS
    a real API response, no false claim of SMS/email delivery.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

SIM_NOTE = "SIMULATED DISPATCH — live SMS/email/API gateways are deployment integration points."

RECIPIENTS = ("LEA", "Bank", "I4C")
CHANNELS = ("SMS", "Email", "API", "Dashboard")

# Map a UPI handle suffix to the issuing bank (for fund-freeze routing).
_UPI_BANK = {
    "okhdfcbank": "HDFC Bank", "okicici": "ICICI Bank", "oksbi": "State Bank of India",
    "okaxis": "Axis Bank", "ybl": "Yes Bank (PhonePe)", "paytm": "Paytm Payments Bank",
    "apl": "Amazon Pay",
}


def _fmt_inr(amount: float | int | None) -> str:
    return "Rs " + f"{int(round(amount or 0)):,}"


def _banks_for_mules(mule_identifiers: list[str]) -> list[str]:
    banks: list[str] = []
    for m in mule_identifiers:
        if "@" in m:
            suffix = m.split("@", 1)[1].lower()
            bank = _UPI_BANK.get(suffix)
            if bank and bank not in banks:
                banks.append(bank)
    return banks or ["All FIs via CFCFRMS"]


def build_alert(
    zone: dict,
    mule_identifiers: list[str],
    candidate_atms: list[dict],
    now: Optional[datetime] = None,
) -> dict:
    """Assemble the structured micro-intelligence alert for one cash-out zone."""
    now = now or datetime.now(timezone.utc)
    fc = zone.get("forecast", {}) or {}
    zone_atms = [a for a in candidate_atms if a.get("nearest_zone_id") == zone["zone_id"]]
    return {
        "alert_id": f"ALERT-Z{zone['zone_id']}-{int(now.timestamp())}",
        "generated_at": now.isoformat(),
        "is_simulated": True,
        "note": SIM_NOTE,
        "severity": "HIGH" if fc.get("likelihood_pct", 0) >= 60 else "MEDIUM",
        "zone": {
            "zone_id": zone["zone_id"],
            "area_name": zone["area_name"],
            "centroid_lat": zone["centroid_lat"],
            "centroid_lng": zone["centroid_lng"],
        },
        "likelihood_pct": fc.get("likelihood_pct"),
        "predicted_window": fc.get("predicted_window"),
        "amount_at_risk": zone.get("total_amount", 0.0),
        "ring_ids": zone.get("ring_ids", []),
        "mule_identifiers": list(mule_identifiers),
        "candidate_atms": [
            {"atm_id": a["atm_id"], "bank": a["bank"], "name": a["name"],
             "distance_km": a["distance_km"]}
            for a in zone_atms[:5]
        ],
    }


# --- recipient scoping -------------------------------------------------------


def scope_alert(alert: dict, recipient: str) -> dict:
    """Return recipient-scoped content. Same alert, different emphasis:
      LEA  -> location / patrol (where to watch, which ATMs, when).
      Bank -> fund-freeze (which mule accounts to block, amount).
      I4C  -> full national coordination view.
    """
    z = alert["zone"]
    base = {
        "recipient_type": recipient,
        "alert_id": alert["alert_id"],
        "is_simulated": True,
        "severity": alert["severity"],
    }
    if recipient == "LEA":
        base.update({
            "recipient": f"Cyber Cell / Patrol, {z['area_name']}",
            "focus": "location-and-patrol",
            "zone": z["area_name"],
            "centroid": [z["centroid_lat"], z["centroid_lng"]],
            "predicted_window": alert["predicted_window"],
            "likelihood_pct": alert["likelihood_pct"],
            "candidate_atms": alert["candidate_atms"],
            "amount_at_risk": alert["amount_at_risk"],
            "mule_identifiers": alert["mule_identifiers"],
            "action": (
                f"Prioritise monitoring of {z['area_name']} and the listed ATMs during "
                f"the predicted window {alert['predicted_window']}. Decision-support only."
            ),
        })
    elif recipient == "Bank":
        base.update({
            "recipient": "Nodal Officer / CFCFRMS — " + ", ".join(_banks_for_mules(alert["mule_identifiers"])),
            "focus": "fund-freeze",
            "accounts_to_freeze": alert["mule_identifiers"],
            "issuing_banks": _banks_for_mules(alert["mule_identifiers"]),
            "amount_at_risk": alert["amount_at_risk"],
            "ring_ids": alert["ring_ids"],
            "action": (
                "Requested: initiate fund-freeze / lien on the listed mule identifiers "
                "via CFCFRMS. Decision-support request — not an executed freeze."
            ),
        })
    else:  # I4C
        base.update({
            "recipient": "I4C National Coordination, MHA",
            "focus": "national-coordination",
            "zone": z["area_name"],
            "centroid": [z["centroid_lat"], z["centroid_lng"]],
            "predicted_window": alert["predicted_window"],
            "likelihood_pct": alert["likelihood_pct"],
            "amount_at_risk": alert["amount_at_risk"],
            "ring_ids": alert["ring_ids"],
            "mule_identifiers": alert["mule_identifiers"],
            "candidate_atms": alert["candidate_atms"],
            "action": "Coordinate cross-jurisdiction response between the LEA and bank nodal points.",
        })
    return base


# --- channel adapters --------------------------------------------------------


def format_channel(scoped: dict, channel: str) -> Any:
    """Format one scoped alert for one channel. SMS/Email are strings; API and
    Dashboard are structured payloads."""
    like = scoped.get("likelihood_pct")
    like_s = f"{like}%" if like is not None else "n/a"
    win = scoped.get("predicted_window", "n/a")
    amt = _fmt_inr(scoped.get("amount_at_risk"))

    if channel == "SMS":
        if scoped["recipient_type"] == "Bank":
            accts = ", ".join(scoped["accounts_to_freeze"][:3])
            body = (f"[DHANRAKSHAK·SIM] FREEZE REQ {scoped['severity']}: "
                    f"mule a/c {accts} | {amt} at risk | ring {scoped['ring_ids']}. CFCFRMS.")
        else:
            body = (f"[DHANRAKSHAK·SIM] {scoped['severity']} cash-out {scoped.get('zone')} "
                    f"~{like_s} by {win} | {amt} at risk. Monitor listed ATMs.")
        return body[:320]

    if channel == "Email":
        subject = f"[SIMULATED] DHANRAKSHAK alert {scoped['alert_id']} — {scoped['recipient_type']}"
        lines = [
            f"> {SIM_NOTE}",
            "",
            f"**To:** {scoped['recipient']}",
            f"**Severity:** {scoped['severity']}   **Focus:** {scoped['focus']}",
            "",
        ]
        if scoped["recipient_type"] == "Bank":
            lines += [
                f"**Amount at risk:** {amt}",
                f"**Mule identifiers to freeze:** {', '.join(scoped['accounts_to_freeze'])}",
                f"**Issuing banks:** {', '.join(scoped['issuing_banks'])}",
                f"**Linked rings:** {scoped['ring_ids']}",
            ]
        else:
            lines += [
                f"**Zone:** {scoped.get('zone')}  ({scoped.get('centroid')})",
                f"**Predicted window:** {win}   **Likelihood:** {like_s}",
                f"**Amount at risk:** {amt}",
            ]
            atms = scoped.get("candidate_atms", [])
            if atms:
                lines.append("**Candidate ATMs to monitor:**")
                lines += [f"- {a['bank']} · {a['name']} ({a['distance_km']}km)" for a in atms]
        lines += ["", f"**Action:** {scoped['action']}"]
        return {"subject": subject, "body_markdown": "\n".join(lines)}

    if channel == "API":
        # Genuinely real: this IS the structured JSON payload an integration
        # would receive. No false delivery claim.
        return scoped

    if channel == "Dashboard":
        title = f"{scoped['severity']} · {scoped['recipient_type']} · {scoped.get('zone', 'cash-out alert')}"
        return {"title": title, "body": scoped["action"], "severity": scoped["severity"],
                "is_simulated": True}

    raise ValueError(f"unknown channel {channel}")
