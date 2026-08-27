"""DHANRAKSHAK API (SPEC §8).

Flow: ingest/extract complaints -> /analyze (linking + scoring) -> clusters ->
brief. Analysis results are cached in-process so GET /clusters and the brief
route are cheap; /analyze recomputes from the current stored complaints.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from backend import auth
from sqlmodel import Session, delete, select

from backend.db import engine, init_db
from backend.engine.brief import generate_brief
from backend.engine.flags import compute_flags
from backend.engine.filters import apply_filters, filter_summary
from backend.engine.ledger import append_brief_block, load_chain, verify_chain
from backend.engine.linking import _parse_ts, find_chains
from backend.engine.dispatch import (
    CHANNELS,
    RECIPIENTS,
    SIM_NOTE,
    build_alert,
    format_channel,
    scope_alert,
)
from backend.engine.scoring import score_clusters
from backend.engine.withdrawal import predict_cashout
from backend.models import AuditBlock, ExtractedComplaint

logger = logging.getLogger(__name__)

SYNTHETIC_PATH = Path("data/synthetic_complaints.json")

# In-process cache of the most recent /analyze result.
_analysis: dict = {"clusters": [], "chains": [], "params": {}, "unlocated_ids": []}

# Live-feed streaming state: a server-side queue of synthetic complaints played
# one at a time to demonstrate real-time ingestion.
_stream: dict = {"queue": [], "index": 0}

# Simulated dispatch log (who / what channel / when / what content).
_dispatch_log: list = []


def _row_from_dict(r: dict) -> ExtractedComplaint:
    """Build an ExtractedComplaint row from a synthetic-complaint dict."""
    amount = r.get("amount")
    narrative = r.get("narrative_summary") or ""
    return ExtractedComplaint(
        raw_text=r.get("raw_text", ""),
        amount=amount,
        currency=r.get("currency", "INR"),
        fraud_type=r.get("fraud_type", "other"),
        mule_identifiers=list(r.get("mule_identifiers", []) or []),
        victim_location_text=r.get("victim_location_text"),
        victim_lat=r.get("victim_lat"),
        victim_lng=r.get("victim_lng"),
        cashout_location_text=r.get("cashout_location_text"),
        cashout_lat=r.get("cashout_lat"),
        cashout_lng=r.get("cashout_lng"),
        cashout_timestamp=_parse_ts(r.get("cashout_timestamp")),
        incident_timestamp=_parse_ts(r.get("incident_timestamp")),
        narrative_summary=narrative,
        is_synthetic=bool(r.get("is_synthetic", True)),
        flags=compute_flags(amount, narrative),
    )


def _recompute(session: Session):
    """Full pipeline recompute over ALL stored complaints; refresh the cache.
    Returns (complaints, chains, scored, cashout). Full recompute is honest and
    fast enough at this scale (measured sub-second) — we report the real time."""
    complaints = _all_complaints(session)
    chains = find_chains(complaints, min_size=2)
    scored = score_clusters(complaints)
    cashout = predict_cashout(complaints, chains=chains)
    _analysis.update(
        {
            "clusters": scored["clusters"],
            "chains": [c.to_dict() for c in chains],
            "unlocated_ids": scored["unlocated_ids"],
            "params": scored["params"],
            "filters": {},
        }
    )
    return complaints, chains, scored, cashout


def _chain_containing(chains, complaint_id):
    for ch in chains:
        if complaint_id in ch.complaint_ids:
            return ch
    return None


def _warm_sklearn() -> None:
    """Pay the ~23s cold sklearn/scipy import at startup, not on first /analyze."""
    try:
        from datetime import datetime, timedelta

        now = datetime(2026, 1, 1, 12, 0, 0)
        dummy = [
            {
                "id": -1, "victim_lat": 18.59, "victim_lng": 73.73,
                "victim_location_text": "warmup", "mule_identifiers": ["w@x"],
                "fraud_type": "other", "amount": 1.0,
                "incident_timestamp": now.isoformat(),
            },
            {
                "id": -2, "victim_lat": 18.5905, "victim_lng": 73.7305,
                "victim_location_text": "warmup", "mule_identifiers": ["w@x"],
                "fraud_type": "other", "amount": 1.0,
                "incident_timestamp": (now - timedelta(hours=1)).isoformat(),
            },
            {
                "id": -3, "victim_lat": 18.5910, "victim_lng": 73.7310,
                "victim_location_text": "warmup", "mule_identifiers": ["w@x"],
                "fraud_type": "other", "amount": 1.0,
                "incident_timestamp": (now - timedelta(hours=2)).isoformat(),
            },
        ]
        score_clusters(dummy, now=now)
        logger.info("sklearn warmed at startup")
    except Exception as e:  # never block startup on warmup
        logger.warning("sklearn warmup skipped: %s", e)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    _warm_sklearn()
    yield


app = FastAPI(title="DHANRAKSHAK", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --- request bodies ----------------------------------------------------------


class ComplaintIn(BaseModel):
    text: str


class BulkIn(BaseModel):
    texts: list[str]


# --- helpers -----------------------------------------------------------------


def _store_complaint(session: Session, extracted: ExtractedComplaint) -> ExtractedComplaint:
    extracted.flags = compute_flags(extracted.amount, extracted.narrative_summary or "")
    session.add(extracted)
    session.commit()
    session.refresh(session_obj := extracted)
    return session_obj


def _all_complaints(session: Session) -> list[ExtractedComplaint]:
    return list(session.exec(select(ExtractedComplaint)).all())


# --- routes ------------------------------------------------------------------


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


# --- auth + RBAC -------------------------------------------------------------


class LoginIn(BaseModel):
    username: str
    password: str


def current_user(authorization: Optional[str] = Header(default=None)) -> Optional[dict]:
    """Resolve the caller from a 'Bearer <token>' header, or None if absent/invalid."""
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    return auth.verify_token(authorization.split(" ", 1)[1].strip())


def require_user(user: Optional[dict] = Depends(current_user)) -> dict:
    # PRODUCTION INTEGRATION POINT — SSO / secrets vault / rate-limiting.
    if user is None:
        raise HTTPException(status_code=401, detail="authentication required")
    return user


@app.post("/auth/login")
def login(body: LoginIn) -> dict:
    u = auth.authenticate(body.username, body.password)
    if u is None:
        raise HTTPException(status_code=401, detail="invalid username or password")
    return {"token": auth.make_token(u["u"], u["role"]), "username": u["u"], "role": u["role"]}


@app.get("/auth/me")
def me(user: dict = Depends(require_user)) -> dict:
    return {"username": user["u"], "role": user["role"], "scope": _role_scope(user["role"])}


@app.get("/auth/demo-credentials")
def demo_credentials() -> dict:
    """Demo accounts, shown on the login screen (it's a demo, SPEC §2)."""
    return {
        "note": "DEMO accounts — passwords are PBKDF2-hashed server-side, shown here only because this is a demo.",
        "accounts": [
            {"username": u, "password": pw, "role": role}
            for u, (pw, role) in auth.DEMO_CREDENTIALS.items()
        ],
    }


def _role_scope(role: str) -> dict:
    """What a role sees / can't see (also drives the frontend adaptation)."""
    return {
        auth.ADMIN: {"sees": "everything (national)", "alerts": "all",
                     "cashout_detail": "full (patrol + freeze accounts)"},
        auth.I4C: {"sees": "full national coordination view", "alerts": "all",
                   "cashout_detail": "full (patrol + freeze accounts)"},
        auth.LEA: {"sees": "activity + cash-out zones (patrol focus)", "alerts": "LEA-routed only",
                   "cashout_detail": "location/patrol; NOT the bank freeze account list"},
        auth.BANK: {"sees": "fund-freeze view (mule accounts)", "alerts": "Bank-routed only",
                    "cashout_detail": "freeze accounts; NOT full national patrol detail"},
    }.get(role, {})


@app.post("/complaints")
def create_complaint(body: ComplaintIn) -> dict:
    from backend.llm import get_extractor

    extractor = get_extractor()
    extracted = extractor.extract(body.text)
    with Session(engine) as session:
        stored = _store_complaint(session, extracted)
        return stored.model_dump()


@app.post("/complaints/bulk")
def create_complaints_bulk(body: BulkIn) -> dict:
    from backend.llm import get_extractor

    extractor = get_extractor()
    stored_ids: list[int] = []
    with Session(engine) as session:
        for text in body.texts:
            extracted = extractor.extract(text)
            stored = _store_complaint(session, extracted)
            stored_ids.append(stored.id)
    return {"stored": len(stored_ids), "ids": stored_ids}


@app.post("/ingest/synthetic")
def ingest_synthetic() -> dict:
    if not SYNTHETIC_PATH.exists():
        raise HTTPException(
            status_code=404,
            detail=f"{SYNTHETIC_PATH} not found — run data/generate_synthetic.py first.",
        )
    payload = json.loads(SYNTHETIC_PATH.read_text(encoding="utf-8"))
    rows = payload.get("complaints", [])
    inserted = 0
    with Session(engine) as session:
        # Idempotent load (SPEC §2 demo-reset intent): clear any existing
        # SYNTHETIC rows first so clicking "Load synthetic demo data" twice
        # yields exactly one dataset, never a doubled one. Live-extracted
        # (non-synthetic) complaints are left untouched.
        removed = session.exec(
            delete(ExtractedComplaint).where(ExtractedComplaint.is_synthetic == True)  # noqa: E712
        ).rowcount
        for r in rows:
            amount = r.get("amount")
            narrative = r.get("narrative_summary") or ""
            complaint = ExtractedComplaint(
                raw_text=r.get("raw_text", ""),
                amount=amount,
                currency=r.get("currency", "INR"),
                fraud_type=r.get("fraud_type", "other"),
                mule_identifiers=list(r.get("mule_identifiers", []) or []),
                victim_location_text=r.get("victim_location_text"),
                victim_lat=r.get("victim_lat"),
                victim_lng=r.get("victim_lng"),
                cashout_location_text=r.get("cashout_location_text"),
                cashout_lat=r.get("cashout_lat"),
                cashout_lng=r.get("cashout_lng"),
                cashout_timestamp=_parse_ts(r.get("cashout_timestamp")),
                incident_timestamp=_parse_ts(r.get("incident_timestamp")),
                narrative_summary=narrative,
                is_synthetic=True,
                flags=compute_flags(amount, narrative),
            )
            session.add(complaint)
            inserted += 1
        session.commit()
    return {
        "ingested": inserted,
        "cleared_existing_synthetic": removed,
        "source": str(SYNTHETIC_PATH),
        "is_synthetic": True,
    }


@app.post("/analyze")
def analyze(
    fraud_type: Optional[str] = None,
    time_window: Optional[str] = None,
    state: Optional[str] = None,
    city: Optional[str] = None,
) -> dict:
    """Run linking + scoring, optionally on a FILTERED subset (PS deliverable b).

    HONEST RECOMPUTE: filters select a subset of complaints FIRST, then linking
    and scoring run on exactly that subset. Clusters, activity scores, durations
    and chains all reflect only the complaints that pass the filter — this is not
    a display-only mask over full-dataset results. Change a filter and a
    cluster's score changes with it. Filters are composable.
    """
    with Session(engine) as session:
        all_complaints = _all_complaints(session)

    active = filter_summary(fraud_type, time_window, state, city)
    complaints = apply_filters(
        all_complaints,
        fraud_type=fraud_type,
        time_window=time_window,
        state=state,
        city=city,
    )

    if not complaints:
        # Honest empty result when a filter combo matches too little to cluster.
        _analysis.update(
            {"clusters": [], "chains": [], "unlocated_ids": [], "params": {},
             "filters": active}
        )
        return {
            "clusters": [], "chains": [], "count": 0,
            "total_before_filter": len(all_complaints), "filters": active,
        }

    # Recompute the whole pipeline on the filtered subset.
    chains = find_chains(complaints, min_size=2)
    scored = score_clusters(complaints)

    _analysis.update(
        {
            "clusters": scored["clusters"],
            "chains": [c.to_dict() for c in chains],
            "unlocated_ids": scored["unlocated_ids"],
            "params": scored["params"],
            "filters": active,
        }
    )
    return {
        "clusters": scored["clusters"],
        "chains": _analysis["chains"],
        "params": scored["params"],
        "unlocated_ids": scored["unlocated_ids"],
        "count": len(complaints),
        "total_before_filter": len(all_complaints),
        "filters": active,
    }


class OneComplaintIn(BaseModel):
    text: Optional[str] = None          # raw complaint -> LLM extraction
    complaint: Optional[dict] = None    # pre-extracted synthetic complaint dict


def _ingest_one_and_measure(row: ExtractedComplaint, extract_ms: float = 0.0) -> dict:
    """Insert ONE complaint, recompute the whole pipeline, measure the real
    actionable lag (receipt -> updated prediction). Returns the update + lag."""
    t0 = time.perf_counter()
    with Session(engine) as session:
        session.add(row)
        session.commit()
        session.refresh(row)
        new_id = row.id
        complaints, chains, scored, cashout = _recompute(session)
    lag_ms = (time.perf_counter() - t0) * 1000.0

    joined = _chain_containing(chains, new_id)
    joined_ring = None
    if joined is not None and joined.member_count > 1:
        joined_ring = {
            "chain_id": joined.chain_id,
            "member_count": joined.member_count,
            "shared_identifiers": joined.shared_identifiers,
            "total_amount": joined.total_amount,
        }
    return {
        "complaint_id": new_id,
        "victim_location_text": row.victim_location_text,
        "fraud_type": getattr(row.fraud_type, "value", row.fraud_type),
        "mule_identifiers": row.mule_identifiers,
        "joined_ring": joined_ring,
        # honest, measured processing time — NOT fabricated
        "lag_ms": round(lag_ms, 1),
        "extract_ms": round(extract_ms, 1),
        "full_recompute": True,
        "total_complaints": len(complaints),
        "clusters": scored["clusters"],
        "cashout": cashout,
    }


@app.post("/ingest/one")
def ingest_one(body: OneComplaintIn) -> dict:
    """Real-time path: one complaint in -> extraction (if raw) -> re-link,
    re-cluster, re-score, re-predict -> updated map + measured actionable lag."""
    if body.complaint:
        row = _row_from_dict(body.complaint)
        return _ingest_one_and_measure(row)
    if body.text:
        from backend.llm import get_extractor

        te = time.perf_counter()
        extracted = get_extractor().extract(body.text)
        extract_ms = (time.perf_counter() - te) * 1000.0
        extracted.flags = compute_flags(extracted.amount, extracted.narrative_summary or "")
        return _ingest_one_and_measure(extracted, extract_ms=extract_ms)
    raise HTTPException(status_code=400, detail="provide 'text' or 'complaint'")


@app.post("/stream/init")
def stream_init(shuffle: bool = True) -> dict:
    """Prepare the live feed: clear the DB and queue the synthetic complaints to
    be played one at a time. Shuffled by default so rings assemble progressively
    rather than in perfect blocks."""
    if not SYNTHETIC_PATH.exists():
        raise HTTPException(status_code=404, detail=f"{SYNTHETIC_PATH} not found")
    rows = json.loads(SYNTHETIC_PATH.read_text(encoding="utf-8")).get("complaints", [])
    rows = list(rows)
    if shuffle:
        import random

        random.Random(7).shuffle(rows)
    with Session(engine) as session:
        session.exec(delete(ExtractedComplaint))
        session.commit()
    _stream["queue"] = rows
    _stream["index"] = 0
    _analysis.update({"clusters": [], "chains": [], "unlocated_ids": [], "params": {}, "filters": {}})
    return {"queued": len(rows), "index": 0}


@app.post("/stream/next")
def stream_next() -> dict:
    """Play the next queued complaint through the real-time path."""
    q, i = _stream["queue"], _stream["index"]
    if i >= len(q):
        return {"done": True, "index": i, "total": len(q)}
    row = _row_from_dict(q[i])
    result = _ingest_one_and_measure(row)
    _stream["index"] += 1
    result["done"] = False
    result["index"] = _stream["index"]
    result["total"] = len(q)
    return result


@app.get("/stream/status")
def stream_status() -> dict:
    return {
        "index": _stream["index"],
        "total": len(_stream["queue"]),
        "done": _stream["index"] >= len(_stream["queue"]),
    }


@app.post("/predict-cashout")
def predict_cashout_route(
    fraud_type: Optional[str] = None,
    time_window: Optional[str] = None,
    state: Optional[str] = None,
    city: Optional[str] = None,
) -> dict:
    """Predicted cash-out view (distinct from /analyze's fraud-activity view).

    Infers CANDIDATE mule cash-out zones (clustering ring cash-out locations)
    and CANDIDATE ATMs to monitor nearby. Honest framing per SPEC §2: not
    confirmed withdrawals, no transaction data. Respects the same filters so the
    two views stay in sync when the officer drills down.
    """
    with Session(engine) as session:
        all_complaints = _all_complaints(session)

    complaints = apply_filters(
        all_complaints, fraud_type=fraud_type, time_window=time_window,
        state=state, city=city,
    )
    if not complaints:
        return {"cashout_zones": [], "candidate_atms": [], "params": {},
                "filters": filter_summary(fraud_type, time_window, state, city)}

    chains = find_chains(complaints, min_size=2)
    result = predict_cashout(complaints, chains=chains)
    result["filters"] = filter_summary(fraud_type, time_window, state, city)
    return result


def _zone_and_mules(zone_id: int):
    """Recompute (unfiltered) and return (zone, mule_identifiers, candidate_atms)
    for the given cash-out zone, or (None, [], []) if not found."""
    with Session(engine) as session:
        complaints = _all_complaints(session)
    if not complaints:
        return None, [], []
    chains = find_chains(complaints, min_size=2)
    pred = predict_cashout(complaints, chains=chains)
    zone = next((z for z in pred["cashout_zones"] if z["zone_id"] == zone_id), None)
    if zone is None:
        return None, [], pred["candidate_atms"]
    # Mule identifiers = union of the rings feeding this zone.
    ring_ids = set(zone.get("ring_ids", []))
    mules: list[str] = []
    for ch in chains:
        if ch.chain_id in ring_ids:
            for m in ch.shared_identifiers:
                if m not in mules:
                    mules.append(m)
    return zone, mules, pred["candidate_atms"]


class DispatchIn(BaseModel):
    zone_id: int
    recipients: list[str] = list(RECIPIENTS)
    channels: list[str] = list(CHANNELS)


@app.post("/alerts/dispatch")
def dispatch_alert(body: DispatchIn, user: dict = Depends(require_user)) -> dict:
    """Generate a structured micro-intelligence alert for a cash-out zone and
    ROUTE it to the selected recipients + channels. Simulated dispatch — formats
    and logs the alert, does NOT send real SMS/email (§2). Ties into the ledger."""
    zone, mules, atms = _zone_and_mules(body.zone_id)
    if zone is None:
        raise HTTPException(status_code=404, detail=f"cash-out zone {body.zone_id} not found")

    alert = build_alert(zone, mules, atms)
    recipients = [r for r in body.recipients if r in RECIPIENTS] or list(RECIPIENTS)
    channels = [c for c in body.channels if c in CHANNELS] or list(CHANNELS)

    dispatches = []
    for recipient in recipients:
        scoped = scope_alert(alert, recipient)
        for channel in channels:
            payload = format_channel(scoped, channel)
            record = {
                "dispatch_id": f"{alert['alert_id']}-{recipient}-{channel}",
                "timestamp": alert["generated_at"],
                "recipient_type": recipient,
                "recipient": scoped["recipient"],
                "channel": channel,
                "alert_id": alert["alert_id"],
                "severity": alert["severity"],
                "is_simulated": True,
                # PRODUCTION INTEGRATION POINT — live SMS/email/API gateway send.
                "delivery": "simulated (not sent)",
                "payload": payload,
            }
            _dispatch_log.append(record)
            dispatches.append(record)

    # Tamper-evident evidence trail: record the dispatch in the audit ledger.
    ledger_block = None
    try:
        with Session(engine) as session:
            summary = (
                f"DISPATCH {alert['alert_id']} -> {','.join(recipients)} "
                f"via {','.join(channels)} (simulated)"
            )
            ledger_block = append_brief_block(
                session,
                cluster_id=zone["zone_id"],
                chain_ids=alert["ring_ids"],
                brief_content=json.dumps(alert, sort_keys=True),
                payload_summary=summary,
            )
    except Exception as e:  # ledger must never break a dispatch
        logger.warning("ledger append for dispatch failed: %s", e)

    return {
        "alert": alert,
        "dispatches": dispatches,
        "ledger_block_index": ledger_block["index"] if ledger_block else None,
        "note": SIM_NOTE,
    }


@app.get("/alerts")
def get_alerts(user: dict = Depends(require_user)) -> dict:
    """The simulated dispatch log, ROLE-SCOPED: LEA sees LEA-routed dispatches,
    Bank sees Bank-routed, I4C/Admin see all (coordination)."""
    role = user["role"]
    if role in (auth.I4C, auth.ADMIN):
        visible = list(_dispatch_log)
    else:
        # LEA -> recipient_type "LEA"; Bank -> "Bank"
        want = auth.LEA if role == auth.LEA else auth.BANK
        visible = [d for d in _dispatch_log if d["recipient_type"] == want]
    return {"dispatches": visible, "count": len(visible), "role": role, "note": SIM_NOTE}


@app.get("/alerts/api/{zone_id}")
def alert_api_payload(zone_id: int, user: dict = Depends(require_user)) -> dict:
    """The genuinely-functional API channel, ROLE-SCOPED. I4C/Admin get the full
    alert; LEA gets the location/patrol scope (NO freeze account list); Bank gets
    the fund-freeze scope (NO full national patrol detail). This IS a real API
    response — no SMS/email delivery claim."""
    zone, mules, atms = _zone_and_mules(zone_id)
    if zone is None:
        raise HTTPException(status_code=404, detail=f"cash-out zone {zone_id} not found")
    alert = build_alert(zone, mules, atms)
    role = user["role"]
    if role in (auth.I4C, auth.ADMIN):
        return {"role": role, "scope": "full", "alert": alert}
    scoped = scope_alert(alert, auth.LEA if role == auth.LEA else auth.BANK)
    return {"role": role, "scope": scoped["focus"], "alert": scoped}


@app.get("/filter-options")
def filter_options() -> dict:
    """Options to populate the drill-down filter controls (fraud types, time
    windows, and states/cities present in the geo reference)."""
    import json as _json
    from pathlib import Path as _Path

    from backend.models import FraudType

    geo = _json.loads(_Path("data/india_geo.json").read_text(encoding="utf-8"))
    states: dict[str, set] = {}
    for row in geo.get("areas", []):
        states.setdefault(row.get("state", "Unknown"), set()).add(row["city"])
    return {
        "fraud_types": [t.value for t in FraudType],
        "time_windows": ["6h", "24h", "48h", "72h", "all"],
        "states": sorted(states.keys()),
        "cities_by_state": {s: sorted(c) for s, c in sorted(states.items())},
    }


@app.get("/clusters")
def get_clusters() -> dict:
    return {
        "clusters": _analysis["clusters"],
        "params": _analysis.get("params", {}),
        "filters": _analysis.get("filters", {}),
    }


@app.get("/clusters/{cluster_id}/brief")
def get_brief(cluster_id: int) -> dict:
    cluster = next(
        (c for c in _analysis["clusters"] if c["cluster_id"] == cluster_id), None
    )
    if cluster is None:
        raise HTTPException(
            status_code=404,
            detail=f"cluster {cluster_id} not found — call POST /analyze first.",
        )
    with Session(engine) as session:
        by_id = {c.id: c for c in _all_complaints(session)}
    brief = generate_brief(cluster, _analysis["chains"], complaints_by_id=by_id)
    return {"cluster_id": cluster_id, "brief_markdown": brief}


@app.post("/clusters/{cluster_id}/issue-brief")
def issue_brief(cluster_id: int) -> dict:
    """Formally ISSUE a brief (distinct from GET .../brief which only previews).

    Issuing = generate the brief AND record its issuance in the tamper-evident
    audit ledger as an intelligence product with chain-of-custody. Previewing a
    brief creates no ledger entry; issuing does. This keeps the ledger a record
    of deliberate issuance, not of every glance.
    """
    cluster = next(
        (c for c in _analysis["clusters"] if c["cluster_id"] == cluster_id), None
    )
    if cluster is None:
        raise HTTPException(
            status_code=404,
            detail=f"cluster {cluster_id} not found — call POST /analyze first.",
        )
    with Session(engine) as session:
        by_id = {c.id: c for c in _all_complaints(session)}
        brief = generate_brief(cluster, _analysis["chains"], complaints_by_id=by_id)
        summary = (
            f"{cluster['area_name']} · score {cluster['activity_score']:.2f} · "
            f"{len(cluster['chain_ids'])} ring(s) · "
            f"₹{int(round(cluster.get('total_amount', 0))):,}"
        )
        block = append_brief_block(
            session,
            cluster_id=cluster_id,
            chain_ids=cluster["chain_ids"],
            brief_content=brief,
            payload_summary=summary,
        )
    return {"cluster_id": cluster_id, "block": block, "brief_markdown": brief}


@app.get("/ledger")
def get_ledger() -> dict:
    with Session(engine) as session:
        chain = load_chain(session)
    return {"blocks": chain, "length": len(chain)}


@app.get("/ledger/verify")
def get_ledger_verify() -> dict:
    with Session(engine) as session:
        chain = load_chain(session)
    return verify_chain(chain)


@app.post("/ledger/demo/simulate-tamper")
def simulate_tamper(index: int) -> dict:
    """DEMO ONLY — simulate an attacker altering an already-issued brief, to
    demonstrate that verify_chain detects it. Mutates the stored brief_hash of
    block `index` WITHOUT recomputing block_hash (exactly what a tamperer cannot
    avoid). Not a production capability; it exists to make the integrity
    guarantee visible. Re-issue or /reset-ledger to restore a clean chain.
    """
    with Session(engine) as session:
        block = session.get(AuditBlock, index)
        if block is None:
            raise HTTPException(status_code=404, detail=f"no block at index {index}")
        if index == 0:
            raise HTTPException(status_code=400, detail="refusing to tamper genesis in demo")
        original = block.brief_hash
        # Simulate an altered brief: change the committed content hash. Note we
        # do NOT recompute block_hash — that is precisely what a tamperer cannot
        # do without breaking the chain, which is what verify_chain catches.
        block.brief_hash = hashlib.sha256((original + "::ALTERED").encode()).hexdigest()
        session.add(block)
        session.commit()
    return {
        "tampered_index": index,
        "note": "brief_hash mutated to simulate alteration; run GET /ledger/verify",
    }


@app.post("/ledger/reset")
def reset_ledger() -> dict:
    """Clear the audit ledger (demo convenience). Separate from /reset so the
    audit trail is not wiped just by reloading complaint data."""
    with Session(engine) as session:
        session.exec(delete(AuditBlock))
        session.commit()
    return {"status": "ledger reset"}


@app.post("/reset")
def reset() -> dict:
    # Clears complaints + analysis cache. Does NOT touch the audit ledger — an
    # audit trail should survive a data reload. Use /ledger/reset to clear it.
    with Session(engine) as session:
        session.exec(delete(ExtractedComplaint))
        session.commit()
    _analysis.update({"clusters": [], "chains": [], "unlocated_ids": [], "params": {}})
    _dispatch_log.clear()
    return {"status": "reset", "note": "audit ledger preserved; use /ledger/reset to clear it"}
