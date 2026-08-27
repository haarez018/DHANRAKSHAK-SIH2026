"""Tests for the predicted cash-out (withdrawal) view.

Load-bearing property: cash-out zones are computed from mule CASH-OUT locations,
which are deliberately in DIFFERENT cities from where victims are — so this view
tells a genuinely different story than the fraud-activity view. And honesty:
nothing here claims a confirmed withdrawal.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from backend.engine.linking import find_chains
from backend.engine.scoring import score_clusters
from backend.engine.withdrawal import load_atms, predict_cashout


def _load_dataset():
    p = Path(__file__).resolve().parents[2] / "data" / "synthetic_complaints.json"
    return json.loads(p.read_text(encoding="utf-8"))["complaints"]


def test_dataset_has_cashout_distinct_from_victim():
    """A ring's victims and cash-out must be in different cities (the whole
    point of the view)."""
    data = _load_dataset()
    # Chain A: victims Andheri Mumbai, cash-out Karol Bagh New Delhi.
    a = [c for c in data if c["_gen_tag"] == "chain:A_large_stale"]
    assert a
    assert all(c["victim_location_text"].endswith("Mumbai") for c in a)
    assert all(c["cashout_location_text"].endswith("New Delhi") for c in a)
    # victim coords and cash-out coords are far apart
    c0 = a[0]
    assert abs(c0["victim_lat"] - c0["cashout_lat"]) > 5  # Mumbai vs Delhi latitude


def test_cashout_zones_differ_from_activity_clusters():
    """The cash-out zones must NOT be the same places as the victim-activity
    clusters — prove the two views diverge."""
    data = _load_dataset()
    chains = find_chains(data, min_size=2)

    activity = score_clusters(data)
    activity_areas = {c["area_name"] for c in activity["clusters"][:8]}

    pred = predict_cashout(data, chains=chains)
    zone_areas = {z["area_name"] for z in pred["cashout_zones"]}

    assert zone_areas, "expected cash-out zones"
    # The top cash-out hubs (Delhi/Kolkata/Hyderabad hub areas) are not the top
    # victim-activity areas (Andheri/Thane/Hinjewadi...).
    assert not zone_areas.issubset(activity_areas)
    # Specifically, cash-out concentrates in the hub areas:
    hub_hits = [z for z in pred["cashout_zones"] if any(
        h in z["area_name"] for h in ("Karol Bagh", "Salt Lake", "Gachibowli"))]
    assert hub_hits, f"expected hub zones, got {zone_areas}"


def test_candidate_atms_ranked_and_proximity_based():
    data = _load_dataset()
    pred = predict_cashout(data)
    atms = pred["candidate_atms"]
    assert atms, "expected candidate ATMs near cash-out zones"
    # sorted by watch_score desc
    scores = [a["watch_score"] for a in atms]
    assert scores == sorted(scores, reverse=True)
    # every candidate is within the watch radius and has a distance
    for a in atms:
        assert a["distance_km"] <= 6.0 + 1e-9
        assert a["status"] == "candidate — monitor"
    # a hub ATM (Karol Bagh / Salt Lake / Gachibowli) should be among candidates
    assert any(a["atm_id"].startswith(("ATM-DEL", "ATM-KOL", "ATM-HYD")) for a in atms)


def test_prediction_is_deterministic():
    data = _load_dataset()
    a = predict_cashout(data)
    b = predict_cashout(data)
    assert a["cashout_zones"] == b["cashout_zones"]
    assert a["candidate_atms"] == b["candidate_atms"]


def test_empty_when_no_rings():
    # Singletons only (no shared mule) -> no rings -> no cash-out zones.
    data = [
        {"id": 1, "fraud_type": "otp_scam", "mule_identifiers": ["solo@x"],
         "amount": 1, "victim_location_text": "Andheri, Mumbai",
         "victim_lat": 19.1, "victim_lng": 72.8,
         "cashout_location_text": "Karol Bagh, New Delhi",
         "cashout_lat": 28.65, "cashout_lng": 77.19,
         "incident_timestamp": "2026-08-24T10:00:00"},
    ]
    pred = predict_cashout(data)
    assert pred["cashout_zones"] == []
    assert pred["candidate_atms"] == []


def test_no_confirmed_withdrawal_language():
    """Honesty gate: no code/output text may claim a confirmed withdrawal."""
    data = _load_dataset()
    pred = predict_cashout(data)
    blob = json.dumps(pred).lower()
    # The honest disclaimer ("not confirmed withdrawals ... no transaction data")
    # must be present...
    assert "not confirmed withdrawals" in blob
    assert "no transaction data" in blob
    # ...and no AFFIRMATIVE claim of a confirmed withdrawal / observed transaction.
    for banned in ("will withdraw", "withdrawal confirmed", "transaction detected",
                   "definitely withdraw", "guaranteed withdrawal"):
        assert banned not in blob, f"withdrawal output contains banned phrase: {banned}"
    # ATMs are candidates only.
    for a in pred["candidate_atms"]:
        assert a["status"] == "candidate — monitor"


def test_atms_are_real_infrastructure_labeled():
    atms = load_atms()
    assert len(atms) >= 20
    assert all("bank" in a and "lat" in a and "lng" in a for a in atms)
