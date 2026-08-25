"""Component 3 — Scoring & clustering (SPEC §6).

Pipeline:
  1. Geocode each complaint (area/city -> lat/lng) via data/india_geo.json,
     preferring coordinates already on the record. Unresolvable locations are
     EXCLUDED from clustering and reported separately — never defaulted to a
     city centre (that would invent a phantom cluster).
  2. DBSCAN (haversine) over the resolved coords -> geographic clusters.
  3. A TRANSPARENT activity_score in [0,1] per cluster:
        activity_score = w_recency*recency + w_size*size + w_linkage*linkage
     Every cluster carries a `score_breakdown` with the three RAW component
     values, the weights, and the WEIGHTED contributions — so the UI can answer
     "why is this cluster red" with three numbers and a formula, not a black box.

KEY DESIGN DECISION (flagged per prompt §4) — linkage is measured WITHIN the
geographic cluster. `linkage_density` = fraction of the cluster's complaints
that belong to a real multi-complaint mule-chain (Component 2), vs singletons /
unlinked noise. Consequence, by design: a geographic cluster full of unlinked
same-area noise scores LOW on linkage even when it is dense and recent — so
geography alone cannot manufacture a falsely alarming red zone. Clustering
(geography) and linking (shared mules) are different axes; the score combines
them rather than conflating them.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

import numpy as np
from sklearn.cluster import DBSCAN

from backend.config import settings
from backend.engine.linking import _get, _parse_ts, duration_fields, find_chains

_EARTH_RADIUS_KM = 6371.0088
_GEO_PATH = Path("data/india_geo.json")


@dataclass
class RiskClusterResult:
    cluster_id: int
    centroid_lat: float
    centroid_lng: float
    area_name: str
    complaint_ids: list[int]
    chain_ids: list[int]
    total_amount: float
    activity_score: float
    score_breakdown: dict
    member_count: int = 0
    latest: Optional[datetime] = None
    earliest: Optional[datetime] = None

    def to_dict(self) -> dict:
        return {
            "cluster_id": self.cluster_id,
            "centroid_lat": round(self.centroid_lat, 6),
            "centroid_lng": round(self.centroid_lng, 6),
            "area_name": self.area_name,
            "complaint_ids": sorted(self.complaint_ids),
            "chain_ids": sorted(self.chain_ids),
            "total_amount": self.total_amount,
            "member_count": self.member_count,
            "activity_score": self.activity_score,
            "score_breakdown": self.score_breakdown,
            "latest": self.latest.isoformat() if self.latest else None,
            "earliest": self.earliest.isoformat() if self.earliest else None,
            "duration": duration_fields(self.earliest, self.latest),
        }


# --- Geocoding ---------------------------------------------------------------


@lru_cache(maxsize=1)
def _geo_index() -> dict[str, tuple[float, float]]:
    """area/city lookup -> (lat, lng). Keys are lowercased 'area' and 'area, city'."""
    data = json.loads(_GEO_PATH.read_text(encoding="utf-8"))
    idx: dict[str, tuple[float, float]] = {}
    for row in data.get("areas", []):
        lat, lng = float(row["lat"]), float(row["lng"])
        area = str(row["area"]).strip().lower()
        city = str(row["city"]).strip().lower()
        idx[area] = (lat, lng)
        idx[f"{area}, {city}"] = (lat, lng)
        idx[city] = (lat, lng)  # bare city as a coarse fallback
    return idx


def geocode(complaint: Any) -> Optional[tuple[float, float]]:
    """Resolve a complaint to (lat, lng).

    Order: coordinates already on the record (the generator's jittered points)
    -> geo-file lookup on 'victim_location_text' -> None (unresolvable).
    Returns None rather than guessing — the caller excludes it from clustering.
    """
    lat = _get(complaint, "victim_lat")
    lng = _get(complaint, "victim_lng")
    if lat is not None and lng is not None:
        return float(lat), float(lng)

    loc = _get(complaint, "victim_location_text")
    if not loc:
        return None
    key = str(loc).strip().lower()
    idx = _geo_index()
    if key in idx:
        return idx[key]
    # try just the area part before a comma
    head = key.split(",")[0].strip()
    if head in idx:
        return idx[head]
    return None


# --- Scoring components -------------------------------------------------------


def recency_factor(latest: Optional[datetime], now: datetime,
                   half_life_hours: float) -> float:
    """Exponential decay with a half-life. 0h -> 1.0, one half-life -> 0.5, etc.

    A cluster whose most recent complaint just landed scores ~1; one whose
    latest complaint is a half-life old scores 0.5. Clamped to [0,1].
    """
    if latest is None:
        return 0.0
    hours = max(0.0, (now - latest).total_seconds() / 3600.0)
    return float(0.5 ** (hours / half_life_hours))


def size_factor(count: int, max_count: int) -> float:
    """Log-scaled, max-normalised cluster size in [0,1].

    Log so a 30-complaint cluster is not treated as 30x a 1-complaint one
    (diminishing returns); max-normalised against the largest cluster in the
    current run so the busiest hotspot anchors 1.0.
    """
    if max_count <= 1 or count <= 1:
        return 0.0 if max_count <= 1 else math.log1p(count) / math.log1p(max_count)
    return float(math.log1p(count) / math.log1p(max_count))


def linkage_density(cluster_ids: list[int], chained_ids: set[int]) -> float:
    """Fraction of the cluster's complaints that belong to a real mule-chain.

    THIS IS MEASURED WITHIN THE GEOGRAPHIC CLUSTER (design decision above): a
    dense clump of unlinked noise -> few chained -> low linkage -> low score.
    """
    if not cluster_ids:
        return 0.0
    linked = sum(1 for cid in cluster_ids if cid in chained_ids)
    return linked / len(cluster_ids)


# --- Main entry point --------------------------------------------------------


def score_clusters(
    complaints: Iterable[Any],
    now: Optional[datetime] = None,
) -> dict:
    """Cluster + score. Returns {clusters, unlocated_ids, params}.

    Deterministic for a fixed input + `now`. `now` defaults to the latest
    incident timestamp in the data (so a fixed dataset scores identically
    regardless of wall-clock), falling back to datetime.now().
    """
    complaints = list(complaints)

    # Resolve coordinates; keep unlocated complaints out of clustering.
    located: list[tuple[Any, tuple[float, float]]] = []
    unlocated_ids: list[int] = []
    for c in complaints:
        coord = geocode(c)
        if coord is None:
            unlocated_ids.append(_get(c, "id"))
        else:
            located.append((c, coord))

    # Reference 'now' = latest timestamp in the data (stable scoring on a fixed
    # dataset), else wall clock.
    all_ts = [_parse_ts(_get(c, "incident_timestamp")) for c in complaints]
    all_ts = [t for t in all_ts if t is not None]
    if now is None:
        now = max(all_ts) if all_ts else datetime.now()

    params = {
        "weights": {
            "recency": settings.score_w_recency,
            "size": settings.score_w_size,
            "linkage": settings.score_w_linkage,
        },
        "recency_half_life_hours": settings.recency_half_life_hours,
        "dbscan_eps_km": settings.dbscan_eps_km,
        "dbscan_min_samples": settings.dbscan_min_samples,
        "formula": (
            "activity_score = w_recency*recency_factor "
            "+ w_size*normalized_size + w_linkage*linkage_density"
        ),
        "reference_now": now.isoformat(),
    }

    if not located:
        return {"clusters": [], "unlocated_ids": unlocated_ids, "params": params}

    # Which complaints belong to a real (>=2) mule-chain — for linkage_density.
    chains = find_chains(complaints, min_size=2)
    chained_ids: set[int] = {cid for ch in chains for cid in ch.complaint_ids}

    # DBSCAN on haversine distance. Coordinates in radians; eps in radians.
    coords_rad = np.radians([[coord[0], coord[1]] for _, coord in located])
    eps_rad = settings.dbscan_eps_km / _EARTH_RADIUS_KM
    labels = DBSCAN(
        eps=eps_rad,
        min_samples=settings.dbscan_min_samples,
        metric="haversine",
    ).fit_predict(coords_rad)

    # Group located complaints by DBSCAN label (skip -1 = noise/unclustered).
    groups: dict[int, list[int]] = {}
    for (c, _coord), label in zip(located, labels):
        if label == -1:
            continue
        groups.setdefault(int(label), []).append(_get(c, "id"))

    if not groups:
        return {"clusters": [], "unlocated_ids": unlocated_ids, "params": params}

    max_count = max(len(ids) for ids in groups.values())

    by_id = {_get(c, "id"): c for c in complaints}
    chain_id_of: dict[int, int] = {}
    for ch in chains:
        for cid in ch.complaint_ids:
            chain_id_of[cid] = ch.chain_id

    results: list[RiskClusterResult] = []
    for label, ids in groups.items():
        members = [by_id[i] for i in ids]
        lats = [float(_get(m, "victim_lat") or geocode(m)[0]) for m in members]
        lngs = [float(_get(m, "victim_lng") or geocode(m)[1]) for m in members]
        centroid_lat = sum(lats) / len(lats)
        centroid_lng = sum(lngs) / len(lngs)

        ts = [_parse_ts(_get(m, "incident_timestamp")) for m in members]
        ts = [t for t in ts if t is not None]
        latest = max(ts) if ts else None
        earliest = min(ts) if ts else None

        rec = recency_factor(latest, now, settings.recency_half_life_hours)
        siz = size_factor(len(ids), max_count)
        link = linkage_density(ids, chained_ids)

        wr, ws, wl = (
            settings.score_w_recency,
            settings.score_w_size,
            settings.score_w_linkage,
        )
        c_rec, c_siz, c_link = wr * rec, ws * siz, wl * link
        score = c_rec + c_siz + c_link

        # Human-readable area label = most common location text in the cluster.
        loc_counts: dict[str, int] = {}
        for m in members:
            loc = _get(m, "victim_location_text") or "Unknown"
            loc_counts[loc] = loc_counts.get(loc, 0) + 1
        area_name = max(loc_counts, key=loc_counts.get)

        cluster_chain_ids = sorted({chain_id_of[i] for i in ids if i in chain_id_of})
        total_amount = round(sum(float(_get(m, "amount") or 0.0) for m in members), 2)

        breakdown = {
            "recency": {"raw": round(rec, 4), "weight": wr, "weighted": round(c_rec, 4)},
            "size": {"raw": round(siz, 4), "weight": ws, "weighted": round(c_siz, 4)},
            "linkage": {"raw": round(link, 4), "weight": wl, "weighted": round(c_link, 4)},
            "formula": params["formula"],
            "hours_since_latest": (
                round((now - latest).total_seconds() / 3600.0, 1) if latest else None
            ),
            "linked_members": sum(1 for i in ids if i in chained_ids),
            "total_members": len(ids),
            "duration": duration_fields(earliest, latest),
        }

        results.append(
            RiskClusterResult(
                cluster_id=0,  # assigned after sort
                centroid_lat=centroid_lat,
                centroid_lng=centroid_lng,
                area_name=area_name,
                complaint_ids=sorted(ids),
                chain_ids=cluster_chain_ids,
                total_amount=total_amount,
                activity_score=round(score, 4),
                score_breakdown=breakdown,
                member_count=len(ids),
                latest=latest,
                earliest=earliest,
            )
        )

    # Sort by activity_score desc; assign stable cluster_ids in ranked order.
    results.sort(key=lambda r: (-r.activity_score, -r.member_count, r.area_name))
    for idx, r in enumerate(results, start=1):
        r.cluster_id = idx

    return {
        "clusters": [r.to_dict() for r in results],
        "unlocated_ids": unlocated_ids,
        "params": params,
    }
