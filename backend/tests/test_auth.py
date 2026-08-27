"""Auth + role-based access control (PS deliverable c: secure interface)."""
from __future__ import annotations

import importlib
import json
import os

import pytest
from fastapi.testclient import TestClient

from backend import auth


# --- unit: hashing + tokens --------------------------------------------------


def test_passwords_are_hashed_not_plaintext():
    # No stored value equals the plaintext; every hash is pbkdf2 with a salt.
    for username, (pw, role) in auth.DEMO_CREDENTIALS.items():
        stored = auth.USERS[username]["password_hash"]
        assert stored != pw
        assert stored.startswith("pbkdf2$")
        assert pw not in stored  # plaintext never embedded
        assert auth.verify_password(pw, stored) is True
        assert auth.verify_password("wrong", stored) is False


def test_hash_is_salted_unique():
    h1 = auth.hash_password("same")
    h2 = auth.hash_password("same")
    assert h1 != h2  # different salt each time
    assert auth.verify_password("same", h1)
    assert auth.verify_password("same", h2)


def test_token_roundtrip_and_tamper():
    t = auth.make_token("admin", auth.ADMIN)
    assert auth.verify_token(t) == {"u": "admin", "role": auth.ADMIN}
    # tamper the body -> signature fails
    body, sig = t.split(".")
    assert auth.verify_token(f"{body}x.{sig}") is None
    assert auth.verify_token("garbage") is None


# --- integration: login + RBAC ----------------------------------------------


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    db = tmp_path_factory.mktemp("db") / "auth.db"
    os.environ["DB_PATH"] = str(db)
    import backend.config as config
    importlib.reload(config)
    import backend.db as db_mod
    importlib.reload(db_mod)
    import backend.main as main
    importlib.reload(main)
    with TestClient(main.app) as c:
        yield c


def _login(client, username, password):
    return client.post("/auth/login", json={"username": username, "password": password})


def _token(client, username, password):
    return _login(client, username, password).json()["token"]


def _hdr(token):
    return {"Authorization": f"Bearer {token}"}


def test_login_correct_and_incorrect(client):
    ok = _login(client, "admin", "admin123")
    assert ok.status_code == 200
    assert ok.json()["role"] == auth.ADMIN
    assert _login(client, "admin", "wrong").status_code == 401
    assert _login(client, "nobody", "x").status_code == 401


def test_unauthenticated_rejected(client):
    assert client.get("/alerts").status_code == 401
    assert client.get("/alerts/api/1").status_code == 401
    assert client.post("/alerts/dispatch", json={"zone_id": 1}).status_code == 401


def _seed(client):
    admin = _token(client, "admin", "admin123")
    client.post("/reset", headers=_hdr(admin))  # reset is open; fine
    client.post("/ingest/synthetic")
    client.post("/analyze")
    zid = client.post("/predict-cashout").json()["cashout_zones"][0]["zone_id"]
    # dispatch to all recipients so each role has something to see
    client.post("/alerts/dispatch",
                json={"zone_id": zid, "recipients": ["LEA", "Bank", "I4C"], "channels": ["SMS"]},
                headers=_hdr(admin))
    return zid


def test_role_scoping_alerts_log(client):
    _seed(client)
    lea = _token(client, "lea", "lea123")
    bank = _token(client, "bank", "bank123")
    i4c = _token(client, "i4c", "i4c123")

    lea_log = client.get("/alerts", headers=_hdr(lea)).json()
    bank_log = client.get("/alerts", headers=_hdr(bank)).json()
    i4c_log = client.get("/alerts", headers=_hdr(i4c)).json()

    assert all(d["recipient_type"] == "LEA" for d in lea_log["dispatches"])
    assert all(d["recipient_type"] == "Bank" for d in bank_log["dispatches"])
    # I4C sees all recipient types
    assert i4c_log["count"] >= lea_log["count"] + bank_log["count"]


def test_role_scoping_alert_content(client):
    zid = _seed(client)
    lea = _token(client, "lea", "lea123")
    bank = _token(client, "bank", "bank123")
    admin = _token(client, "admin", "admin123")

    lea_alert = client.get(f"/alerts/api/{zid}", headers=_hdr(lea)).json()
    bank_alert = client.get(f"/alerts/api/{zid}", headers=_hdr(bank)).json()
    full = client.get(f"/alerts/api/{zid}", headers=_hdr(admin)).json()

    lea_blob = json.dumps(lea_alert)
    bank_blob = json.dumps(bank_alert)

    # LEA CANNOT see the bank fund-freeze account list.
    assert "accounts_to_freeze" not in lea_blob
    assert lea_alert["alert"]["focus"] == "location-and-patrol"
    # Bank CANNOT see the full candidate-ATM patrol list.
    assert "candidate_atms" not in bank_blob
    assert bank_alert["alert"]["focus"] == "fund-freeze"
    assert "accounts_to_freeze" in bank_blob
    # Admin/I4C sees the FULL alert (both).
    assert full["scope"] == "full"
    assert "mule_identifiers" in json.dumps(full)
    assert "candidate_atms" in json.dumps(full)
