"""Tests for drill-down filters (PS deliverable b).

The load-bearing property: filtering re-runs linking + scoring on the SUBSET, so
scores/clusters reflect only the complaints that pass the filter — never a
display mask over full-dataset results.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from backend.engine.filters import apply_filters, parse_time_window
from backend.engine.linking import find_chains
from backend.engine.scoring import score_clusters

BASE = datetime(2026, 8, 24, 12, 0, 0)


def _load_dataset():
    p = Path(__file__).resolve().parents[2] / "data" / "synthetic_complaints.json"
    return json.loads(p.read_text(encoding="utf-8"))["complaints"]


# --- unit: the selector ------------------------------------------------------


def test_fraud_type_filter_selects_only_that_type():
    data = _load_dataset()
    out = apply_filters(data, fraud_type="digital_arrest")
    assert out, "expected some digital_arrest complaints"
    assert all(c["fraud_type"] == "digital_arrest" for c in out)
    assert len(out) < len(data)


def test_fraud_type_filter_works_on_enum_objects():
    """Regression: the DB returns FraudType ENUM members, not plain strings.
    str(FraudType.digital_arrest) == 'FraudType.digital_arrest', so a naive
    str() compare silently matches nothing. Filter must read .value."""
    from backend.models import ExtractedComplaint, FraudType

    objs = [
        ExtractedComplaint(
            raw_text="x", amount=1, fraud_type=FraudType.digital_arrest,
            mule_identifiers=["m@x"], victim_location_text="Andheri, Mumbai",
        ),
        ExtractedComplaint(
            raw_text="y", amount=1, fraud_type=FraudType.otp_scam,
            mule_identifiers=["n@x"], victim_location_text="Thane, Thane",
        ),
    ]
    out = apply_filters(objs, fraud_type="digital_arrest")
    assert len(out) == 1
    assert out[0].fraud_type == FraudType.digital_arrest


def test_all_or_none_is_no_filter():
    data = _load_dataset()
    assert len(apply_filters(data, fraud_type="all")) == len(data)
    assert len(apply_filters(data, fraud_type=None)) == len(data)


def test_state_filter_selects_only_that_state():
    data = _load_dataset()
    out = apply_filters(data, state="Karnataka")
    assert out
    # Karnataka cities are Bengaluru only in our geo
    assert all(c["victim_location_text"].endswith("Bengaluru") for c in out)


def test_city_filter():
    data = _load_dataset()
    out = apply_filters(data, city="Mumbai")
    assert out
    assert all(c["victim_location_text"].endswith("Mumbai") for c in out)


def test_parse_time_window():
    assert parse_time_window("24h") == 24
    assert parse_time_window("6h") == 6
    assert parse_time_window("all") is None
    assert parse_time_window(None) is None
    assert parse_time_window("48") == 48


def test_time_window_excludes_older():
    # Build 3 complaints at 1h, 30h, 70h before a fixed latest.
    data = [
        {"id": 1, "fraud_type": "otp_scam", "victim_location_text": "Thane, Thane",
         "mule_identifiers": ["m@x"], "amount": 1,
         "incident_timestamp": (BASE - timedelta(hours=1)).isoformat()},
        {"id": 2, "fraud_type": "otp_scam", "victim_location_text": "Thane, Thane",
         "mule_identifiers": ["m@x"], "amount": 1,
         "incident_timestamp": (BASE - timedelta(hours=30)).isoformat()},
        {"id": 3, "fraud_type": "otp_scam", "victim_location_text": "Thane, Thane",
         "mule_identifiers": ["m@x"], "amount": 1,
         "incident_timestamp": (BASE - timedelta(hours=70)).isoformat()},
    ]
    # latest is id1 (BASE-1h). Window 24h -> keep ts >= BASE-25h -> only id1.
    out = apply_filters(data, time_window="24h")
    assert {c["id"] for c in out} == {1}


def test_composable_filters():
    data = _load_dataset()
    both = apply_filters(data, fraud_type="digital_arrest", state="Maharashtra")
    assert all(
        c["fraud_type"] == "digital_arrest"
        and c["victim_location_text"].split(",")[-1].strip()
        in ("Mumbai", "Thane", "Navi Mumbai", "Pune", "Nagpur", "Nashik", "Aurangabad")
        for c in both
    )


# --- integration: scores RECOMPUTE on the subset -----------------------------


def test_scores_recompute_on_filtered_subset():
    """The honest core: score of a cluster under a fraud_type filter is computed
    from ONLY that type's complaints there, so it differs from the all-data score
    (Andheri holds digital_arrest chain A + non-digital singletons/noise)."""
    data = _load_dataset()

    full = score_clusters(data)
    andheri_full = next(c for c in full["clusters"] if c["area_name"] == "Andheri, Mumbai")

    subset = apply_filters(data, fraud_type="digital_arrest")
    filtered = score_clusters(subset)
    andheri_filt = next(
        (c for c in filtered["clusters"] if c["area_name"] == "Andheri, Mumbai"), None
    )
    assert andheri_filt is not None
    # Fewer complaints in the filtered cluster (dropped non-digital_arrest there)
    assert andheri_filt["member_count"] <= andheri_full["member_count"]
    # And the score is computed on the subset, not carried over unchanged.
    # (size/linkage differ once non-chain complaints are removed.)
    assert andheri_filt["score_breakdown"]["total_members"] == andheri_filt["member_count"]


def test_decoys_stay_separate_under_filter():
    """A filter that includes both decoy rings must still keep them separate."""
    data = _load_dataset()
    # Both Dadar decoys are upi_fraud in Mumbai -> filter to that and confirm
    # the two near-miss mules remain in different chains.
    subset = apply_filters(data, fraud_type="upi_fraud", city="Mumbai")
    chains = find_chains(subset, min_size=2)

    def chains_with(mule):
        return {ch.chain_id for ch in chains if mule in ch.shared_identifiers}

    c223 = chains_with("9820011223")
    c232 = chains_with("9820011232")
    assert c223 and c232, "both decoy rings should survive the filter"
    assert c223.isdisjoint(c232), "near-miss decoys merged under filter"


def test_empty_filter_result_is_clean():
    data = _load_dataset()
    # A fraud_type that exists but in a city that has none of it -> empty.
    subset = apply_filters(data, fraud_type="digital_arrest", city="Kolkata")
    scored = score_clusters(subset)
    # No crash; empty or near-empty cluster list.
    assert isinstance(scored["clusters"], list)
