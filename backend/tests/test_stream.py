"""Real-time single-complaint ingestion + lag metric + live feed (PS: real-time,
'Actionable Lag Time')."""
from __future__ import annotations

import importlib
import os

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    db = tmp_path_factory.mktemp("db") / "stream.db"
    os.environ["DB_PATH"] = str(db)
    import backend.config as config
    importlib.reload(config)
    import backend.db as db_mod
    importlib.reload(db_mod)
    import backend.main as main
    importlib.reload(main)
    with TestClient(main.app) as c:
        yield c


def _complaint(mule, area="Andheri, Mumbai", lat=19.12, lng=72.85, ft="digital_arrest"):
    return {
        "raw_text": "streamed complaint",
        "amount": 100000,
        "fraud_type": ft,
        "mule_identifiers": [mule],
        "victim_location_text": area,
        "victim_lat": lat,
        "victim_lng": lng,
        "cashout_location_text": "Karol Bagh, New Delhi",
        "cashout_lat": 28.6512,
        "cashout_lng": 77.1906,
        "incident_timestamp": "2026-08-24T11:59:00",
    }


def test_ingest_one_returns_lag(client):
    assert client.post("/reset").status_code == 200
    r = client.post("/ingest/one", json={"complaint": _complaint("ring@okaxis")})
    assert r.status_code == 200
    body = r.json()
    assert "lag_ms" in body and body["lag_ms"] >= 0
    assert body["full_recompute"] is True
    assert body["total_complaints"] == 1


def test_streamed_complaint_joins_existing_ring(client):
    assert client.post("/reset").status_code == 200
    shared = "hub@okaxis"
    # Two complaints sharing the mule -> a ring of 2.
    client.post("/ingest/one", json={"complaint": _complaint(shared)})
    r2 = client.post("/ingest/one", json={"complaint": _complaint(shared)})
    b2 = r2.json()
    assert b2["joined_ring"] is not None, "second complaint should form a ring"
    assert b2["joined_ring"]["member_count"] == 2
    assert shared in b2["joined_ring"]["shared_identifiers"]

    # A third sharing the same mule -> ring grows to 3 (it JOINED the ring).
    r3 = client.post("/ingest/one", json={"complaint": _complaint(shared)})
    b3 = r3.json()
    assert b3["joined_ring"]["member_count"] == 3
    assert b3["total_complaints"] == 3


def test_unrelated_complaint_does_not_join(client):
    assert client.post("/reset").status_code == 200
    client.post("/ingest/one", json={"complaint": _complaint("aaa@okaxis")})
    r = client.post("/ingest/one", json={"complaint": _complaint("bbb@ybl")})
    assert r.json()["joined_ring"] is None  # different mule, no ring


def test_stream_init_and_next(client):
    init = client.post("/stream/init").json()
    assert init["queued"] > 0
    assert init["index"] == 0

    # Play a few and confirm the DB grows one at a time (no double-count).
    seen = []
    for _ in range(5):
        r = client.post("/stream/next").json()
        assert r["done"] is False
        seen.append(r["total_complaints"])
    assert seen == [1, 2, 3, 4, 5], f"stream double-counted: {seen}"
    assert client.get("/stream/status").json()["index"] == 5


def test_stream_next_is_idempotent_per_call(client):
    """Each /stream/next advances exactly one; total_complaints == index."""
    client.post("/stream/init")
    for expected in range(1, 6):
        r = client.post("/stream/next").json()
        assert r["total_complaints"] == expected
        assert r["index"] == expected
