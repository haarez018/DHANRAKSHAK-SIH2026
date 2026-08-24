"""Deterministic tests for Component 3 — Scoring & clustering (SPEC §6).

The load-bearing test is `test_noise_cluster_scores_lower_on_linkage_than_real_chain`:
a dense, recent, same-area-noise cluster must score LOWER on linkage (and
overall) than a real mule-chain of comparable size and recency. That is the
property that stops the map from lying — geography alone cannot make a red zone.

Small synthetic inputs so tests stay fast and deterministic (one explicit `now`).
"""
from __future__ import annotations

from datetime import datetime, timedelta

from backend.engine.scoring import (
    linkage_density,
    recency_factor,
    score_clusters,
    size_factor,
)

NOW = datetime(2026, 8, 24, 12, 0, 0)

# Two areas far enough apart to always form distinct DBSCAN clusters.
HINJEWADI = (18.5913, 73.7389)
NAGPUR = (21.1420, 79.0662)


def _c(cid, coord, mules, hours_ago=1, amount=1000.0,
       fraud_type="otp_scam", area="TestArea"):
    lat, lng = coord
    return {
        "id": cid,
        "victim_lat": lat,
        "victim_lng": lng,
        "victim_location_text": area,
        "mule_identifiers": list(mules),
        "fraud_type": fraud_type,
        "amount": amount,
        "incident_timestamp": (NOW - timedelta(hours=hours_ago)).isoformat(),
    }


def _jit(coord, i):
    """Tiny deterministic offset (~tens of metres) so points aren't identical."""
    return (coord[0] + i * 0.0005, coord[1] + i * 0.0005)


# --- Component functions in isolation ---------------------------------------


def test_recency_factor_half_life():
    assert recency_factor(NOW, NOW, 24.0) == 1.0
    assert abs(recency_factor(NOW - timedelta(hours=24), NOW, 24.0) - 0.5) < 1e-9
    assert abs(recency_factor(NOW - timedelta(hours=48), NOW, 24.0) - 0.25) < 1e-9
    assert recency_factor(None, NOW, 24.0) == 0.0


def test_recency_factor_is_monotonic_decreasing():
    vals = [recency_factor(NOW - timedelta(hours=h), NOW, 24.0) for h in range(0, 72, 6)]
    assert all(a >= b for a, b in zip(vals, vals[1:]))


def test_size_factor_log_scaled_and_bounded():
    assert size_factor(1, 30) >= 0.0
    assert size_factor(30, 30) == 1.0  # max anchors 1.0
    # log-scaling: 30 is NOT 30x the value of 3
    assert size_factor(30, 30) < 30 * size_factor(3, 30)
    assert 0.0 <= size_factor(10, 30) <= 1.0


def test_linkage_density_fraction_in_chains():
    assert linkage_density([1, 2, 3, 4], {1, 2}) == 0.5
    assert linkage_density([1, 2, 3], set()) == 0.0
    assert linkage_density([1, 2, 3], {1, 2, 3}) == 1.0
    assert linkage_density([], {1}) == 0.0


# --- End-to-end scoring ------------------------------------------------------


def test_all_scores_in_unit_interval():
    complaints = [_c(i, _jit(HINJEWADI, i), ["m@ok"], hours_ago=i) for i in range(6)]
    complaints += [_c(100 + i, _jit(NAGPUR, i), [f"s{i}@ok"], hours_ago=i) for i in range(6)]
    out = score_clusters(complaints, now=NOW)
    assert out["clusters"]
    for cl in out["clusters"]:
        assert 0.0 <= cl["activity_score"] <= 1.0
        b = cl["score_breakdown"]
        for comp in ("recency", "size", "linkage"):
            assert 0.0 <= b[comp]["raw"] <= 1.0


def test_scoring_is_deterministic():
    complaints = [_c(i, _jit(HINJEWADI, i), ["m@ok"], hours_ago=i) for i in range(6)]
    a = score_clusters(complaints, now=NOW)
    b = score_clusters(complaints, now=NOW)
    assert a["clusters"] == b["clusters"]


def test_clusters_sorted_descending_by_score():
    complaints = [_c(i, _jit(HINJEWADI, i), ["m@ok"], hours_ago=0) for i in range(8)]
    complaints += [_c(100 + i, _jit(NAGPUR, i), [f"s{i}@ok"], hours_ago=60) for i in range(4)]
    out = score_clusters(complaints, now=NOW)
    scores = [cl["activity_score"] for cl in out["clusters"]]
    assert scores == sorted(scores, reverse=True)
    assert out["clusters"][0]["cluster_id"] == 1


def test_noise_cluster_scores_lower_on_linkage_than_real_chain():
    """THE load-bearing test. Two clusters, matched on size and recency:
      - REAL: all complaints share one mule -> a real chain -> linkage ~1.
      - NOISE: same-area, same recency, NO shared mule -> linkage 0.
    The noise cluster must score strictly lower on linkage AND overall, even
    though it is just as dense and just as recent.
    """
    shared = "ring@okaxis"
    real = [_c(i, _jit(HINJEWADI, i), [shared], hours_ago=1, area="RealArea")
            for i in range(8)]
    noise = [_c(100 + i, _jit(NAGPUR, i), [f"solo{i}@okaxis"], hours_ago=1, area="NoiseArea")
             for i in range(8)]

    out = score_clusters(real + noise, now=NOW)
    by_area = {cl["area_name"]: cl for cl in out["clusters"]}
    real_cl, noise_cl = by_area["RealArea"], by_area["NoiseArea"]

    # Same size, same recency -> those components are equal...
    assert abs(real_cl["score_breakdown"]["recency"]["raw"]
               - noise_cl["score_breakdown"]["recency"]["raw"]) < 1e-9
    assert abs(real_cl["score_breakdown"]["size"]["raw"]
               - noise_cl["score_breakdown"]["size"]["raw"]) < 1e-9
    # ...but linkage separates them, and overall score follows.
    assert real_cl["score_breakdown"]["linkage"]["raw"] == 1.0
    assert noise_cl["score_breakdown"]["linkage"]["raw"] == 0.0
    assert real_cl["activity_score"] > noise_cl["activity_score"]


def test_breakdown_carries_raw_weight_and_weighted():
    complaints = [_c(i, _jit(HINJEWADI, i), ["m@ok"], hours_ago=1) for i in range(5)]
    out = score_clusters(complaints, now=NOW)
    b = out["clusters"][0]["score_breakdown"]
    for comp in ("recency", "size", "linkage"):
        assert set(b[comp]) == {"raw", "weight", "weighted"}
        assert abs(b[comp]["weighted"] - b[comp]["raw"] * b[comp]["weight"]) < 1e-6
    # Sum of weighted parts == activity_score.
    total = sum(b[c]["weighted"] for c in ("recency", "size", "linkage"))
    assert abs(total - out["clusters"][0]["activity_score"]) < 1e-3
    assert "formula" in b


def test_unresolvable_location_excluded_not_defaulted():
    """A complaint with no coords and an unknown location must be reported as
    unlocated, NOT snapped to a city centre (which would fake a cluster)."""
    good = [_c(i, _jit(HINJEWADI, i), ["m@ok"], hours_ago=1) for i in range(5)]
    bad = {
        "id": 999,
        "victim_lat": None,
        "victim_lng": None,
        "victim_location_text": "Atlantis, Nowhere",
        "mule_identifiers": ["x@ok"],
        "fraud_type": "otp_scam",
        "amount": 1.0,
        "incident_timestamp": (NOW - timedelta(hours=1)).isoformat(),
    }
    out = score_clusters(good + [bad], now=NOW)
    assert 999 in out["unlocated_ids"]
    assert all(999 not in cl["complaint_ids"] for cl in out["clusters"])


def test_params_expose_weights_and_formula():
    out = score_clusters([_c(i, _jit(HINJEWADI, i), ["m@ok"]) for i in range(5)], now=NOW)
    p = out["params"]
    w = p["weights"]
    assert abs(w["recency"] + w["size"] + w["linkage"] - 1.0) < 1e-9
    assert "activity_score" in p["formula"]


def test_recent_hot_beats_stale_when_size_similar():
    """Small-hot should out-rank large-stale is NOT guaranteed (size matters),
    but a recent chain beats an equally-sized stale chain."""
    hot = [_c(i, _jit(HINJEWADI, i), ["hot@ok"], hours_ago=0) for i in range(6)]
    stale = [_c(100 + i, _jit(NAGPUR, i), ["stale@ok"], hours_ago=70) for i in range(6)]
    out = score_clusters(hot + stale, now=NOW)
    by_area = {cl["area_name"]: cl for cl in out["clusters"]}
    # Same size, same linkage; recency decides.
    assert by_area["TestArea"]  # both share the default area name
    hot_cl = max(out["clusters"], key=lambda c: c["activity_score"])
    assert hot_cl["score_breakdown"]["recency"]["raw"] > 0.9
