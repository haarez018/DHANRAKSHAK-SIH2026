"""End-to-end API tests (SPEC §8). Uses a temp DB so it never touches the demo
DB, and drives the full flow: ingest synthetic -> analyze -> clusters -> brief.
"""
from __future__ import annotations

import importlib
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Expected dataset size read from the generated file, so these tests track the
# dataset instead of hardcoding a count that changes when the dataset grows.
DATASET_SIZE = len(
    json.loads(
        (Path(__file__).resolve().parents[2] / "data" / "synthetic_complaints.json")
        .read_text(encoding="utf-8")
    )["complaints"]
)


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    # Point the app at a throwaway DB before importing it.
    db = tmp_path_factory.mktemp("db") / "test.db"
    os.environ["DB_PATH"] = str(db)

    import backend.config as config
    importlib.reload(config)
    import backend.db as db_mod
    importlib.reload(db_mod)
    import backend.main as main
    importlib.reload(main)

    with TestClient(main.app) as c:
        yield c


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_full_flow_ingest_analyze_clusters_brief(client):
    assert client.post("/reset").status_code == 200

    ing = client.post("/ingest/synthetic")
    assert ing.status_code == 200
    assert ing.json()["ingested"] == DATASET_SIZE

    an = client.post("/analyze")
    assert an.status_code == 200
    body = an.json()
    assert body["count"] == DATASET_SIZE
    assert body["clusters"], "expected clusters"
    # params expose the transparent formula + weights
    assert "activity_score" in body["params"]["formula"]

    # every cluster carries chain_ids (Dadar contract) and a breakdown
    for cl in body["clusters"]:
        assert "chain_ids" in cl
        assert 0.0 <= cl["activity_score"] <= 1.0
        assert set(cl["score_breakdown"]) >= {"recency", "size", "linkage"}

    # GET /clusters mirrors the analysis
    gc = client.get("/clusters")
    assert gc.status_code == 200
    assert len(gc.json()["clusters"]) == len(body["clusters"])


def test_dadar_cluster_has_two_separate_rings(client):
    # (ingest+analyze already ran in previous test; state persists in module scope)
    clusters = client.get("/clusters").json()["clusters"]
    # Find the cluster that contains the phone-decoy pair mules.
    chains = client.post("/analyze").json()["chains"]
    an = client.get("/clusters").json()["clusters"]

    # Locate a cluster whose chains include the two near-miss phone decoys.
    def mules_of_chain(cid):
        ch = next((c for c in chains if c["chain_id"] == cid), None)
        return set(ch["shared_identifiers"]) if ch else set()

    dadar = None
    for cl in an:
        allm = set()
        for cid in cl["chain_ids"]:
            allm |= mules_of_chain(cid)
        if {"9820011223", "9820011232"} <= allm:
            dadar = cl
            break

    assert dadar is not None, "decoy-pair cluster not found"
    # Two DISTINCT chains, not merged into one.
    assert len(dadar["chain_ids"]) >= 2
    ring_mules = [mules_of_chain(cid) for cid in dadar["chain_ids"]]
    # The two decoy mules live in different rings.
    r_223 = [i for i, m in enumerate(ring_mules) if "9820011223" in m]
    r_232 = [i for i, m in enumerate(ring_mules) if "9820011232" in m]
    assert r_223 and r_232 and r_223 != r_232


def test_brief_names_both_rings_and_stays_honest(client):
    clusters = client.get("/clusters").json()["clusters"]
    chains = client.post("/analyze").json()["chains"]

    def mules_of_chain(cid):
        ch = next((c for c in chains if c["chain_id"] == cid), None)
        return set(ch["shared_identifiers"]) if ch else set()

    dadar = None
    for cl in client.get("/clusters").json()["clusters"]:
        allm = set()
        for cid in cl["chain_ids"]:
            allm |= mules_of_chain(cid)
        if {"9820011223", "9820011232"} <= allm:
            dadar = cl
            break
    assert dadar is not None

    r = client.get(f"/clusters/{dadar['cluster_id']}/brief")
    assert r.status_code == 200
    md = r.json()["brief_markdown"]

    # Names both rings, as separate.
    assert "9820011223" in md and "9820011232" in md
    assert "distinct rings" in md.lower() or "separate" in md.lower()
    # SYNTHETIC banner present (§2).
    assert "SYNTHETIC DEMO DATA" in md
    lowered = md.lower()
    # Honesty: the disclaimer that this is NOT a prediction must be present...
    assert "not a prediction" in lowered
    # ...and no affirmative prediction / certainty / enforcement claim appears.
    for banned in (
        "predicts", "we predict", "will withdraw", "will happen",
        "guaranteed", "% accurate", "100% accurate", "freeze", "block the account",
    ):
        assert banned not in lowered, f"brief contains banned term: {banned}"
    # Decision-support framing present.
    assert "monitoring" in lowered


def test_double_ingest_does_not_double_data(client):
    """Regression: clicking 'Load synthetic demo data' twice must NOT stack two
    copies (root cause of the inflated/flattened scores caught on inspection)."""
    assert client.post("/reset").status_code == 200

    first = client.post("/ingest/synthetic").json()
    assert first["ingested"] == DATASET_SIZE

    a1 = client.post("/analyze").json()
    thane1 = next(c for c in a1["clusters"] if c["area_name"] == "Thane, Thane")

    # Second load on a populated DB — the idempotent path clears synthetics first.
    second = client.post("/ingest/synthetic").json()
    assert second["ingested"] == DATASET_SIZE
    assert second["cleared_existing_synthetic"] == DATASET_SIZE  # it removed the prior load

    a2 = client.post("/analyze").json()
    assert a2["count"] == DATASET_SIZE, "double-ingest doubled the dataset"
    thane2 = next(c for c in a2["clusters"] if c["area_name"] == "Thane, Thane")

    # Same clean data -> identical cluster size and score, not inflated.
    assert thane2["member_count"] == thane1["member_count"]
    assert thane2["member_count"] < 40  # verified clean Thane is 27, not ~54
    assert abs(thane2["activity_score"] - thane1["activity_score"]) < 1e-9


def test_reset_clears_everything(client):
    assert client.post("/reset").status_code == 200
    an = client.post("/analyze").json()
    assert an["count"] == 0
    assert an["clusters"] == []
