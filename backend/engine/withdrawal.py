"""Predicted cash-out (withdrawal) view — a DISTINCT lens from the fraud-activity
hotspot view.

HONESTY (SPEC §2 — hard requirements, read before changing anything here):
  - This system has NO transaction or bank data. It does NOT observe withdrawals.
  - It infers CANDIDATE cash-out zones from where mule activity concentrates
    (the `cashout_location_text` on ring complaints), and flags CANDIDATE ATMs
    to monitor by proximity to those zones. Everything is "candidate / watch",
    never "confirmed", never "a withdrawal will happen here".
  - The fraud-activity view shows where victims report; this view shows inferred
    mule cash-out. They are deliberately different maps.

Method:
  1. Take complaints that belong to a real mule-ring (Component 2), and cluster
     on their CASH-OUT coordinates (not victim coords) -> candidate cash-out
     zones. Unaffiliated singletons scatter and are excluded, so zones reflect
     organised cash-out concentration.
  2. Score each zone transparently: recency of cash-out activity + normalized
     size (how much ring activity funnels there).
  3. Rank ATMs near active zones as candidate watch-points, by zone score x
     proximity decay. Real ATM infrastructure from data/atms.json.
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

import numpy as np
from sklearn.cluster import DBSCAN

from backend.config import settings
from backend.engine.forecast import forecast_zone
from backend.engine.linking import _get, _parse_ts, find_chains

_EARTH_RADIUS_KM = 6371.0088
_ATM_PATH = Path("data/atms.json")

# A candidate ATM must be within this many km of an inferred cash-out zone to be
# flagged for monitoring at all.
ATM_WATCH_RADIUS_KM = 6.0

# Cash-out zone clustering (same haversine/eps philosophy as hotspot clustering).
CASHOUT_EPS_KM = 3.0
CASHOUT_MIN_SAMPLES = 3


def _haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lng1, lat2, lng2 = map(math.radians, [a[0], a[1], b[0], b[1]])
    dlat, dlng = lat2 - lat1, lng2 - lng1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * _EARTH_RADIUS_KM * math.asin(math.sqrt(h))


@lru_cache(maxsize=1)
def load_atms() -> list[dict]:
    # PRODUCTION INTEGRATION POINT — live bank/ATM registry feed.
    # Stubbed for demo with a curated static file of real ATM coordinates.
    data = json.loads(_ATM_PATH.read_text(encoding="utf-8"))
    return data.get("atms", [])


def _recency_factor(latest: Optional[datetime], now: datetime, half_life_hours: float) -> float:
    if latest is None:
        return 0.0
    hours = max(0.0, (now - latest).total_seconds() / 3600.0)
    return float(0.5 ** (hours / half_life_hours))


def predict_cashout(
    complaints: Iterable[Any],
    chains: Optional[list[Any]] = None,
    now: Optional[datetime] = None,
) -> dict:
    """Return {cashout_zones, candidate_atms, params}.

    `chains` may be passed to avoid recomputing linking; otherwise it's derived.
    Deterministic for a fixed input + `now`.
    """
    complaints = list(complaints)
    if chains is None:
        chains = find_chains(complaints, min_size=2)

    # Map complaint id -> its ring (chain) id, and keep only ring complaints.
    chain_of: dict[int, int] = {}
    for ch in chains:
        cid = _get(ch, "chain_id")
        for m in _get(ch, "complaint_ids", []) or []:
            chain_of[m] = cid

    ring_complaints = []
    for c in complaints:
        cid = _get(c, "id")
        if cid in chain_of and _get(c, "cashout_lat") is not None:
            ring_complaints.append(c)

    all_ts = [_parse_ts(_get(c, "incident_timestamp")) for c in complaints]
    all_ts = [t for t in all_ts if t is not None]
    if now is None:
        now = max(all_ts) if all_ts else datetime.now()

    params = {
        "method": "DBSCAN on ring cash-out coordinates; ATM ranking by zone score x proximity decay",
        "cashout_eps_km": CASHOUT_EPS_KM,
        "atm_watch_radius_km": ATM_WATCH_RADIUS_KM,
        "recency_half_life_hours": settings.recency_half_life_hours,
        "disclaimer": (
            "Inferred candidate cash-out zones and ATMs to monitor — based on "
            "mule-activity concentration and ATM proximity. NOT confirmed "
            "withdrawals; the system has no transaction data."
        ),
    }

    if not ring_complaints:
        return {"cashout_zones": [], "candidate_atms": [], "params": params}

    coords_rad = np.radians(
        [[float(_get(c, "cashout_lat")), float(_get(c, "cashout_lng"))] for c in ring_complaints]
    )
    labels = DBSCAN(
        eps=CASHOUT_EPS_KM / _EARTH_RADIUS_KM,
        min_samples=CASHOUT_MIN_SAMPLES,
        metric="haversine",
    ).fit_predict(coords_rad)

    groups: dict[int, list[Any]] = {}
    for c, label in zip(ring_complaints, labels):
        if label == -1:
            continue
        groups.setdefault(int(label), []).append(c)

    if not groups:
        return {"cashout_zones": [], "candidate_atms": [], "params": params}

    max_size = max(len(v) for v in groups.values())

    zones: list[dict] = []
    for label, members in groups.items():
        lats = [float(_get(m, "cashout_lat")) for m in members]
        lngs = [float(_get(m, "cashout_lng")) for m in members]
        centroid = (sum(lats) / len(lats), sum(lngs) / len(lngs))
        ts = [_parse_ts(_get(m, "incident_timestamp")) for m in members]
        ts = [t for t in ts if t is not None]
        latest = max(ts) if ts else None
        rec = _recency_factor(latest, now, settings.recency_half_life_hours)
        siz = math.log1p(len(members)) / math.log1p(max_size) if max_size > 1 else 0.0
        watch = round(0.5 * rec + 0.5 * siz, 4)

        ring_ids = sorted({chain_of[_get(m, "id")] for m in members})
        loc_counts: dict[str, int] = {}
        for m in members:
            loc = _get(m, "cashout_location_text") or "Unknown"
            loc_counts[loc] = loc_counts.get(loc, 0) + 1
        area_name = max(loc_counts, key=loc_counts.get)

        # Spatiotemporal forecast: temporal component uses the modeled CASH-OUT
        # timestamps (characteristic hour-of-day band), falling back to incident
        # time where a cash-out time isn't present.
        cashout_ts = [
            _parse_ts(_get(m, "cashout_timestamp")) or _parse_ts(_get(m, "incident_timestamp"))
            for m in members
        ]
        cashout_ts = [t for t in cashout_ts if t is not None]
        forecast = forecast_zone(
            cashout_points=list(zip(lats, lngs)),
            centroid=centroid,
            timestamps=cashout_ts,
            now=now,
        )

        zones.append(
            {
                "zone_id": 0,  # assigned after sort
                "centroid_lat": round(centroid[0], 6),
                "centroid_lng": round(centroid[1], 6),
                "area_name": area_name,
                "complaint_count": len(members),
                "ring_ids": ring_ids,
                "ring_count": len(ring_ids),
                "total_amount": round(sum(float(_get(m, "amount") or 0.0) for m in members), 2),
                "watch_score": watch,
                "score_breakdown": {
                    "recency": round(rec, 4),
                    "size": round(siz, 4),
                    "formula": "watch_score = 0.5*recency + 0.5*normalized_size",
                    "hours_since_latest": (
                        round((now - latest).total_seconds() / 3600.0, 1) if latest else None
                    ),
                },
                # spatiotemporal predictive layer (likelihood % + time-window)
                "forecast": forecast,
                "_centroid": centroid,  # internal, stripped before return
            }
        )

    # Rank by the spatiotemporal likelihood (the predictive output), not the old
    # pure-spatial watch_score — so the forecast drives prominence.
    zones.sort(key=lambda z: (-z["forecast"]["likelihood_pct"], -z["complaint_count"]))
    for i, z in enumerate(zones, start=1):
        z["zone_id"] = i

    # --- rank candidate ATMs by nearest active zone x proximity decay ---
    candidates: list[dict] = []
    for atm in load_atms():
        atm_pt = (float(atm["lat"]), float(atm["lng"]))
        best = None
        for z in zones:
            dist = _haversine_km(atm_pt, z["_centroid"])
            if best is None or dist < best[0]:
                best = (dist, z)
        if best is None:
            continue
        dist_km, zone = best
        if dist_km > ATM_WATCH_RADIUS_KM:
            continue  # too far from any inferred cash-out zone
        proximity = max(0.0, 1.0 - dist_km / ATM_WATCH_RADIUS_KM)
        atm_score = round(zone["watch_score"] * proximity, 4)
        candidates.append(
            {
                "atm_id": atm["id"],
                "bank": atm["bank"],
                "name": atm["name"],
                "area": atm.get("area"),
                "city": atm.get("city"),
                "lat": atm_pt[0],
                "lng": atm_pt[1],
                "nearest_zone_id": zone["zone_id"],
                "distance_km": round(dist_km, 2),
                "watch_score": atm_score,
                "status": "candidate — monitor",  # never "confirmed"
            }
        )

    candidates.sort(key=lambda a: -a["watch_score"])

    for z in zones:
        z.pop("_centroid", None)

    return {"cashout_zones": zones, "candidate_atms": candidates, "params": params}
