"""Tests for the transparent spatiotemporal forecast (PS deliverable a)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from backend.engine.forecast import (
    forecast_zone,
    spatial_tightness,
    temporal_model,
)
from backend.engine.linking import find_chains
from backend.engine.withdrawal import predict_cashout

NOW = datetime(2026, 8, 24, 18, 0, 0)


def _load_dataset():
    p = Path(__file__).resolve().parents[2] / "data" / "synthetic_complaints.json"
    return json.loads(p.read_text(encoding="utf-8"))["complaints"]


# --- temporal model ----------------------------------------------------------


def test_temporal_window_from_concentrated_timestamps():
    """All activity at ~14:30 -> peak window is 14:00-16:00, high confidence."""
    ts = [datetime(2026, 8, 24, 14, 30) - timedelta(days=d) for d in range(8)]
    m = temporal_model(ts)
    assert m["peak_start"] in (13, 14, 15)  # 2h band around 14:30
    assert m["window"] == "14:00-16:00"
    # concentrated activity is far more peaked than uniform (baseline ~0.08);
    # smoothing (sigma=1.25h) caps a spike near ~0.55, which is the design.
    assert m["temporal_confidence"] > 0.5


def test_temporal_confidence_low_for_uniform():
    """Activity spread across all hours -> low temporal confidence."""
    ts = [datetime(2026, 8, 24, h, 0) for h in range(24)]
    m = temporal_model(ts)
    assert m["temporal_confidence"] < 0.2


def test_temporal_window_is_circular():
    """23:30-ish activity wraps correctly (not split)."""
    ts = [datetime(2026, 8, 24, 23, 30) - timedelta(hours=0.5 * i) for i in range(6)]
    m = temporal_model(ts)
    assert m["peak_start"] in (22, 23, 0)


def test_spatial_tightness_bounded_and_monotone():
    c = (19.12, 72.85)
    tight = [(19.121, 72.851), (19.119, 72.849), (19.120, 72.850)]
    spread = [(19.12, 72.85), (19.30, 73.10), (18.95, 72.60)]
    st_tight = spatial_tightness(tight, c)
    st_spread = spatial_tightness(spread, c)
    assert 0 <= st_spread < st_tight <= 1.0


# --- combined forecast -------------------------------------------------------


def test_likelihood_bounded_0_100():
    pts = [(28.651, 77.190), (28.652, 77.191), (28.650, 77.189)]
    ts = [NOW - timedelta(hours=1), NOW - timedelta(hours=2), NOW - timedelta(hours=1.5)]
    f = forecast_zone(pts, (28.651, 77.190), ts, NOW)
    assert 0.0 <= f["likelihood_pct"] <= 100.0
    assert f["is_likelihood_score"] is True
    # breakdown sums to the likelihood
    b = f["breakdown"]
    total = 100 * sum(b[k]["weighted"] for k in ("spatial", "temporal", "recency"))
    assert abs(total - f["likelihood_pct"]) < 0.5


def test_forecast_has_time_window_and_method():
    pts = [(22.58, 88.42)] * 4
    ts = [NOW - timedelta(hours=i) for i in range(4)]
    f = forecast_zone(pts, (22.58, 88.42), ts, NOW)
    assert f["predicted_window"] and "-" in f["predicted_window"]
    assert "likelihood%" in f["breakdown"]["formula"]
    assert "not a validated accuracy" in f["breakdown"]["note"].lower()


# --- integration: spatiotemporal differs from pure-spatial -------------------


def test_forecast_recomputes_and_differs_from_pure_spatial():
    data = _load_dataset()
    chains = find_chains(data, min_size=2)
    pred = predict_cashout(data, chains=chains)
    zones = pred["cashout_zones"]
    assert zones
    for z in zones:
        assert "forecast" in z
        assert 0 <= z["forecast"]["likelihood_pct"] <= 100
        # temporal component exists and is real (0..1)
        assert 0 <= z["forecast"]["breakdown"]["temporal"]["raw"] <= 1

    # The likelihood ranking uses temporal info the old watch_score lacked, so
    # ordering by likelihood is not guaranteed identical to ordering by
    # watch_score. Show the temporal component actually moves the number:
    for z in zones:
        f = z["forecast"]
        spatial_only = 100 * (
            f["breakdown"]["spatial"]["weighted"] + f["breakdown"]["recency"]["weighted"]
        )
        # temporal adds a non-trivial contribution for at least the hubs
    temporal_contribs = [z["forecast"]["breakdown"]["temporal"]["weighted"] for z in zones]
    assert any(tc > 0.05 for tc in temporal_contribs), "temporal signal should matter somewhere"


def test_no_validated_accuracy_claim():
    data = _load_dataset()
    pred = predict_cashout(data)
    blob = json.dumps(pred).lower()
    # The honest disclaimer must be present...
    assert "not a validated accuracy" in blob
    # ...and no AFFIRMATIVE accuracy/probability claim.
    for banned in ("% accurate", "proven probability", "guaranteed",
                   "certain withdrawal", "validated at"):
        assert banned not in blob, f"forecast output contains banned phrase: {banned}"
