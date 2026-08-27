"""Spatiotemporal cash-out forecast — a TRANSPARENT predictive layer over the
cash-out zones (PS deliverable a: Predictive Analytics Engine).

WHY TRANSPARENT (defensible against "why not a black-box GNN?"): for law
enforcement the forecast may inform action that becomes evidence, so every number
must be explainable and auditable. This is a deliberately white-box model — you
can walk a judge through exactly how each likelihood and time-window is derived.

WHAT IT PRODUCES per active cash-out zone:
  - a likelihood score (0-100%), a DEFINED, COMPUTED quantity — NOT a validated
    accuracy. It is: 100 * (w_s*spatial + w_t*temporal + w_r*recency).
  - a predicted time-window (HH:MM-HH:MM), the peak of the ring's hour-of-day
    activity distribution.
  - a full breakdown so the UI can show "how is this computed?".

THE THREE COMPONENTS (each in [0,1], weights from config sum to 1):
  spatial  = tightness of the cash-out cluster: exp(-mean_dist_to_centroid / s).
             A tight hub (mules withdrawing in one small area) scores high.
  temporal = peakedness of the ring's hour-of-day activity: how much of the
             activity falls in the busiest 2-hour band vs a flat 24h baseline.
             A ring that operates in a tight daily window scores high; a ring
             active around the clock scores low. THIS is the spatiotemporal
             signal the old pure-spatial score lacked.
  recency  = exponential decay since the latest activity (freshness).

HONESTY: this is a likelihood SCORE with a visible formula, explicitly not a
calibrated/validated probability. Labelled as forecast/likelihood everywhere.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Optional

from backend.config import settings

_SPATIAL_SCALE_KM = 3.0   # tightness decay length
_TEMPORAL_SIGMA_H = 1.25  # hour-of-day smoothing kernel width
_EARTH_RADIUS_KM = 6371.0088


def _haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lng1, lat2, lng2 = map(math.radians, [a[0], a[1], b[0], b[1]])
    dlat, dlng = lat2 - lat1, lng2 - lng1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * _EARTH_RADIUS_KM * math.asin(math.sqrt(h))


def spatial_tightness(points: list[tuple[float, float]], centroid: tuple[float, float]) -> float:
    """exp(-mean_distance_to_centroid / scale). Tight cluster -> ~1, spread -> ~0."""
    if not points:
        return 0.0
    mean_dist = sum(_haversine_km(p, centroid) for p in points) / len(points)
    return float(math.exp(-mean_dist / _SPATIAL_SCALE_KM))


def _circular_hour_density(hours: list[float]) -> list[float]:
    """24-bin density over hour-of-day with a wrapped-Gaussian kernel (so 23:00
    and 01:00 are neighbours). Returns a normalised 24-vector summing to 1."""
    dens = [0.0] * 24
    if not hours:
        return dens
    two_sig2 = 2 * _TEMPORAL_SIGMA_H ** 2
    for h in hours:
        for b in range(24):
            d = abs(h - b)
            d = min(d, 24 - d)  # circular distance
            dens[b] += math.exp(-(d * d) / two_sig2)
    total = sum(dens)
    return [d / total for d in dens] if total > 0 else dens


def temporal_model(timestamps: list[datetime]) -> dict:
    """Peak 2-hour activity window + how peaked the daily pattern is.

    temporal_confidence = (mass in busiest 2h band - flat baseline) / (1 - baseline),
    where baseline = 2/24. Uniform activity -> 0; all activity in one 2h band -> 1.
    """
    hours = [t.hour + t.minute / 60.0 for t in timestamps if t is not None]
    dens = _circular_hour_density(hours)
    if sum(dens) == 0:
        return {"peak_start": None, "temporal_confidence": 0.0, "window": None, "density": dens}

    # busiest 2-hour (2-bin) window
    best_start, best_mass = 0, -1.0
    for s in range(24):
        mass = dens[s] + dens[(s + 1) % 24]
        if mass > best_mass:
            best_mass, best_start = mass, s

    baseline = 2.0 / 24.0
    temporal_conf = max(0.0, min(1.0, (best_mass - baseline) / (1.0 - baseline)))
    window = f"{best_start:02d}:00-{(best_start + 2) % 24:02d}:00"
    return {
        "peak_start": best_start,
        "temporal_confidence": round(temporal_conf, 4),
        "window": window,
        "peak_mass": round(best_mass, 4),
        "density": [round(d, 4) for d in dens],
    }


def recency_factor(latest: Optional[datetime], now: datetime, half_life_hours: float) -> float:
    if latest is None:
        return 0.0
    hours = max(0.0, (now - latest).total_seconds() / 3600.0)
    return float(0.5 ** (hours / half_life_hours))


def forecast_zone(
    cashout_points: list[tuple[float, float]],
    centroid: tuple[float, float],
    timestamps: list[datetime],
    now: datetime,
) -> dict:
    """Combine spatial tightness + temporal peakedness + recency into a
    likelihood score (0-100%) and a predicted time-window, with a full,
    walk-a-judge-through breakdown."""
    spatial = spatial_tightness(cashout_points, centroid)
    temporal = temporal_model(timestamps)
    latest = max([t for t in timestamps if t is not None], default=None)
    rec = recency_factor(latest, now, settings.recency_half_life_hours)

    ws, wt, wr = settings.pred_w_spatial, settings.pred_w_temporal, settings.pred_w_recency
    t_conf = temporal["temporal_confidence"]
    likelihood = ws * spatial + wt * t_conf + wr * rec
    likelihood_pct = round(100.0 * likelihood, 1)

    # Next clock occurrence of the predicted window (for display).
    next_window = temporal["window"]
    if temporal["peak_start"] is not None:
        start_h = temporal["peak_start"]
        candidate = now.replace(minute=0, second=0, microsecond=0, hour=start_h % 24)
        if candidate <= now:
            candidate = candidate + timedelta(days=1)
        end = candidate + timedelta(hours=2)
        next_window_dt = f"{candidate:%Y-%m-%d %H:%M}-{end:%H:%M}"
    else:
        next_window_dt = None

    return {
        "likelihood_pct": likelihood_pct,
        "predicted_window": temporal["window"],       # daily hour-band, e.g. 14:00-16:00
        "next_window": next_window_dt,                 # next clock occurrence
        "is_likelihood_score": True,                   # NOT a validated accuracy
        "breakdown": {
            "spatial": {"raw": round(spatial, 4), "weight": ws,
                        "weighted": round(ws * spatial, 4),
                        "meaning": "tightness of cash-out cluster (exp(-mean_dist/scale))"},
            "temporal": {"raw": round(t_conf, 4), "weight": wt,
                         "weighted": round(wt * t_conf, 4),
                         "meaning": "peakedness of hour-of-day activity in busiest 2h band"},
            "recency": {"raw": round(rec, 4), "weight": wr,
                        "weighted": round(wr * rec, 4),
                        "meaning": "exponential decay since latest activity"},
            "formula": "likelihood% = 100 * (w_s*spatial + w_t*temporal + w_r*recency)",
            "note": "Defined likelihood score, not a validated accuracy/probability.",
        },
    }
