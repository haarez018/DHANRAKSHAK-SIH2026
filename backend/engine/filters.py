"""Drill-down filters (PS deliverable b: filter by time, location, crime type).

CRITICAL (honesty): these functions only *select a subset of complaints*. The
caller then re-runs linking + scoring on that subset, so clusters, scores,
durations and chains always reflect exactly the complaints that pass the filter
— never a display-only mask over full-dataset results. A cluster's score can and
should change when a filter changes the complaints it's computed from.

Time reference: the window is measured back from the LATEST complaint timestamp
in the (unfiltered) dataset, not wall-clock. This keeps "last 24h" meaningful
for a fixed synthetic dataset regardless of when it was generated, and matches
the reference `now` scoring uses.
"""
from __future__ import annotations

import json
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

from backend.engine.linking import _get, _parse_ts

_GEO_PATH = Path("data/india_geo.json")

_TIME_WINDOWS = {"6h": 6, "24h": 24, "48h": 48, "72h": 72}


@lru_cache(maxsize=1)
def _city_state_index() -> dict[str, str]:
    """'City' (lowercased) -> state, from the geo file."""
    data = json.loads(_GEO_PATH.read_text(encoding="utf-8"))
    idx: dict[str, str] = {}
    for row in data.get("areas", []):
        idx[str(row["city"]).strip().lower()] = str(row.get("state", "")).strip()
    return idx


def _ftype_str(complaint: Any) -> str:
    """fraud_type as a lowercase string, whether it's a plain str (dict input)
    or a FraudType enum member (DB/ORM input). str(FraudType.x) would give
    'FraudType.x', so we read `.value` when present."""
    v = _get(complaint, "fraud_type")
    return str(getattr(v, "value", v) or "").lower()


def _city_of(complaint: Any) -> Optional[str]:
    """victim_location_text is 'Area, City' -> return 'City'."""
    loc = _get(complaint, "victim_location_text")
    if not loc:
        return None
    parts = [p.strip() for p in str(loc).split(",")]
    return parts[-1] if parts else None


def _state_of(complaint: Any) -> Optional[str]:
    city = _city_of(complaint)
    if not city:
        return None
    return _city_state_index().get(city.lower())


def parse_time_window(value: Optional[str]) -> Optional[int]:
    """'24h'/'6h'/... -> hours. 'all'/None/'' -> None (no time filter)."""
    if not value or str(value).strip().lower() == "all":
        return None
    v = str(value).strip().lower()
    if v in _TIME_WINDOWS:
        return _TIME_WINDOWS[v]
    # accept a bare integer number of hours
    try:
        h = int(v.rstrip("h"))
        return h if h > 0 else None
    except ValueError:
        return None


def apply_filters(
    complaints: Iterable[Any],
    *,
    fraud_type: Optional[str] = None,
    time_window: Optional[str] = None,
    state: Optional[str] = None,
    city: Optional[str] = None,
) -> list[Any]:
    """Return the subset of complaints passing ALL supplied filters (composable).

    Any filter left as None / "all" is not applied. The result is what the
    caller re-links and re-scores.
    """
    items = list(complaints)

    # --- crime category ---
    if fraud_type and str(fraud_type).lower() != "all":
        ft = str(fraud_type).lower()
        items = [c for c in items if _ftype_str(c) == ft]

    # --- location: state and/or city ---
    if state and str(state).lower() != "all":
        st = str(state).strip().lower()
        items = [c for c in items if (_state_of(c) or "").lower() == st]
    if city and str(city).lower() != "all":
        cy = str(city).strip().lower()
        items = [c for c in items if (_city_of(c) or "").lower() == cy]

    # --- time window (measured back from the latest timestamp in the FULL set) ---
    hours = parse_time_window(time_window)
    if hours is not None:
        all_ts = [_parse_ts(_get(c, "incident_timestamp")) for c in complaints]
        all_ts = [t for t in all_ts if t is not None]
        if all_ts:
            ref = max(all_ts)
            cutoff = ref - timedelta(hours=hours)
            kept = []
            for c in items:
                ts = _parse_ts(_get(c, "incident_timestamp"))
                if ts is not None and ts >= cutoff:
                    kept.append(c)
            items = kept

    return items


def filter_summary(
    fraud_type: Optional[str], time_window: Optional[str],
    state: Optional[str], city: Optional[str],
) -> dict:
    """Echo the active filters back to the client (for the 'active filters' UI)."""
    return {
        "fraud_type": fraud_type if (fraud_type and fraud_type.lower() != "all") else None,
        "time_window": time_window if (time_window and time_window.lower() != "all") else None,
        "state": state if (state and state.lower() != "all") else None,
        "city": city if (city and city.lower() != "all") else None,
    }
