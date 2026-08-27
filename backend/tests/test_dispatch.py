"""Tests for the alert & dispatch system (PS deliverable d)."""
from __future__ import annotations

import importlib
import json
import os

import pytest
from fastapi.testclient import TestClient

from backend.engine.dispatch import build_alert, format_channel, scope_alert

# --- unit: alert structure, scoping, channel formatting ----------------------

_ZONE = {
    "zone_id": 1,
    "area_name": "Karol Bagh, New Delhi",
    "centroid_lat": 28.651,
    "centroid_lng": 77.190,
    "total_amount": 4500000.0,
    "ring_ids": [1, 3],
    "forecast": {"likelihood_pct": 64.3, "predicted_window": "15:00-17:00"},
}
_MULES = ["kyc@paytm", "fraud@okhdfcbank", "9820011223"]
_ATMS = [
    {"atm_id": "ATM-DEL-01", "bank": "State Bank of India", "name": "SBI Karol Bagh",
     "distance_km": 0.05, "nearest_zone_id": 1},
]


def test_alert_has_required_structured_fields():
    a = build_alert(_ZONE, _MULES, _ATMS)
    for f in ("zone", "likelihood_pct", "predicted_window", "amount_at_risk",
              "mule_identifiers", "ring_ids", "candidate_atms"):
        assert f in a, f"missing field {f}"
    assert a["is_simulated"] is True
    assert a["mule_identifiers"] == _MULES
    assert a["likelihood_pct"] == 64.3
    assert a["predicted_window"] == "15:00-17:00"


def test_bank_scope_focuses_on_accounts_lea_on_location():
    a = build_alert(_ZONE, _MULES, _ATMS)
    bank = scope_alert(a, "Bank")
    lea = scope_alert(a, "LEA")
    # Bank alert: accounts to freeze, no patrol geography emphasis.
    assert bank["focus"] == "fund-freeze"
    assert bank["accounts_to_freeze"] == _MULES
    assert "freeze" in bank["action"].lower()
    assert "candidate_atms" not in bank
    # LEA alert: location + ATMs + window, not a freeze request.
    assert lea["focus"] == "location-and-patrol"
    assert lea["candidate_atms"] == a["candidate_atms"]
    assert "accounts_to_freeze" not in lea
    assert "monitor" in lea["action"].lower()


def test_channels_format_same_alert_differently():
    a = build_alert(_ZONE, _MULES, _ATMS)
    lea = scope_alert(a, "LEA")
    sms = format_channel(lea, "SMS")
    email = format_channel(lea, "Email")
    api = format_channel(lea, "API")
    dash = format_channel(lea, "Dashboard")
    assert isinstance(sms, str) and len(sms) <= 320 and "SIM" in sms
    assert isinstance(email, dict) and "subject" in email and "body_markdown" in email
    assert isinstance(api, dict) and api["focus"] == "location-and-patrol"  # real JSON payload
    assert isinstance(dash, dict) and "title" in dash and dash["is_simulated"] is True


def test_no_output_claims_real_delivery():
    a = build_alert(_ZONE, _MULES, _ATMS)
    for recipient in ("LEA", "Bank", "I4C"):
        scoped = scope_alert(a, recipient)
        for ch in ("SMS", "Email", "API", "Dashboard"):
            blob = json.dumps(format_channel(scoped, ch)).lower()
            for banned in ("sms sent", "email sent", "message delivered", "successfully sent",
                           "delivered to"):
                assert banned not in blob, f"claims real delivery: {banned}"


# --- integration: dispatch route + log + ledger ------------------------------


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    db = tmp_path_factory.mktemp("db") / "dispatch.db"
    os.environ["DB_PATH"] = str(db)
    import backend.config as config
    importlib.reload(config)
    import backend.db as db_mod
    importlib.reload(db_mod)
    import backend.main as main
    importlib.reload(main)
    with TestClient(main.app) as c:
        yield c


def _auth(client):
    tok = client.post("/auth/login", json={"username": "admin", "password": "admin123"}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def test_dispatch_route_logs_and_ties_into_ledger(client):
    hdr = _auth(client)
    assert client.post("/reset").status_code == 200
    client.post("/ingest/synthetic")
    client.post("/analyze")
    # find a real zone id
    pred = client.post("/predict-cashout").json()
    zid = pred["cashout_zones"][0]["zone_id"]

    r = client.post("/alerts/dispatch", json={
        "zone_id": zid, "recipients": ["LEA", "Bank"], "channels": ["SMS", "Email"]}, headers=hdr)
    assert r.status_code == 200
    body = r.json()
    # 2 recipients x 2 channels = 4 dispatches
    assert len(body["dispatches"]) == 4
    assert all(d["is_simulated"] for d in body["dispatches"])
    # tied into the ledger
    assert body["ledger_block_index"] is not None
    ver = client.get("/ledger/verify").json()
    assert ver["valid"] is True

    # dispatch log records them (admin sees all)
    log = client.get("/alerts", headers=hdr).json()
    assert log["count"] == 4

    # bank dispatch carries accounts to freeze; LEA carries location
    bank = next(d for d in body["dispatches"] if d["recipient_type"] == "Bank" and d["channel"] == "Email")
    assert "freeze" in json.dumps(bank["payload"]).lower()


def test_real_api_channel_endpoint(client):
    hdr = _auth(client)
    pred = client.post("/predict-cashout").json()
    zid = pred["cashout_zones"][0]["zone_id"]
    r = client.get(f"/alerts/api/{zid}", headers=hdr)
    assert r.status_code == 200
    body = r.json()
    # admin gets the full alert wrapped with role/scope
    alert = body["alert"]
    assert alert["zone"]["zone_id"] == zid
    assert "mule_identifiers" in alert and "predicted_window" in alert
