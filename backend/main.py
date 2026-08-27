"""DHANRAKSHAK API (SPEC §8).

Flow: ingest/extract complaints -> /analyze (linking + scoring) -> clusters ->
brief. Analysis results are cached in-process so GET /clusters and the brief
route are cheap; /analyze recomputes from the current stored complaints.
"""
from __future__ import annotations

import hashlib
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlmodel import Session, delete, select

from backend.db import engine, init_db
from backend.engine.brief import generate_brief
from backend.engine.flags import compute_flags
from backend.engine.filters import apply_filters, filter_summary
from backend.engine.ledger import append_brief_block, load_chain, verify_chain
from backend.engine.linking import _parse_ts, find_chains
from backend.engine.scoring import score_clusters
from backend.engine.withdrawal import predict_cashout
from backend.models import AuditBlock, ExtractedComplaint

logger = logging.getLogger(__name__)

SYNTHETIC_PATH = Path("data/synthetic_complaints.json")

# In-process cache of the most recent /analyze result.
_analysis: dict = {"clusters": [], "chains": [], "params": {}, "unlocated_ids": []}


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
    return {"status": "reset", "note": "audit ledger preserved; use /ledger/reset to clear it"}
