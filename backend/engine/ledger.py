"""Hash-chained tamper-evident audit ledger for issued intelligence briefs.

WHAT THIS IS (say it exactly): a permissioned, single-authority, append-only
ledger that uses blockchain's core integrity primitive — hash chaining. Each
block commits to the previous block's hash, so altering any past record breaks
every hash after it and is detectable by verify_chain().

WHAT THIS IS NOT: a distributed blockchain. There is no consensus, no mining, no
peer-to-peer network, no token. That is the correct design for a single law-
enforcement authority issuing intelligence products — and stating the
distinction plainly is the honest, stronger answer (SPEC §2).

Why it matters: intelligence briefs that get acted on can become evidence.
"This brief was issued at this time, about these mule IDs, and provably has not
been altered since" is a real chain-of-custody / evidence-integrity requirement.

The hashing/verification core operates on plain dicts (no DB) so it is trivially
testable; persistence is a thin layer at the bottom.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Optional

GENESIS_PREV_HASH = "0" * 64


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def hash_brief_content(brief_content: str) -> str:
    """The block commits to the brief via this hash, not the full text."""
    return sha256_hex(brief_content)


def _canonical(
    index: int,
    timestamp: str,
    cluster_id: Optional[int],
    chain_ids: list[int],
    brief_hash: str,
    payload_summary: str,
    prev_hash: str,
) -> str:
    """Deterministic serialisation of a block's contents (everything except its
    own block_hash). Any change to any field changes this string, so the
    recomputed block_hash will no longer match — that is the tamper signal."""
    return json.dumps(
        {
            "index": index,
            "timestamp": timestamp,
            "cluster_id": cluster_id,
            "chain_ids": list(chain_ids),
            "brief_hash": brief_hash,
            "payload_summary": payload_summary,
            "prev_hash": prev_hash,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def compute_block_hash(
    index: int,
    timestamp: str,
    cluster_id: Optional[int],
    chain_ids: list[int],
    brief_hash: str,
    payload_summary: str,
    prev_hash: str,
) -> str:
    return sha256_hex(
        _canonical(index, timestamp, cluster_id, chain_ids, brief_hash,
                   payload_summary, prev_hash)
    )


def make_genesis(timestamp: Optional[str] = None) -> dict:
    ts = timestamp or datetime.now(timezone.utc).isoformat()
    block_hash = compute_block_hash(0, ts, None, [], "", "genesis", GENESIS_PREV_HASH)
    return {
        "index": 0,
        "timestamp": ts,
        "cluster_id": None,
        "chain_ids": [],
        "brief_hash": "",
        "payload_summary": "genesis",
        "prev_hash": GENESIS_PREV_HASH,
        "block_hash": block_hash,
    }


def make_block(
    index: int,
    prev_hash: str,
    cluster_id: int,
    chain_ids: list[int],
    brief_content: str,
    payload_summary: str,
    timestamp: Optional[str] = None,
) -> dict:
    ts = timestamp or datetime.now(timezone.utc).isoformat()
    brief_hash = hash_brief_content(brief_content)
    block_hash = compute_block_hash(
        index, ts, cluster_id, chain_ids, brief_hash, payload_summary, prev_hash
    )
    return {
        "index": index,
        "timestamp": ts,
        "cluster_id": cluster_id,
        "chain_ids": list(chain_ids),
        "brief_hash": brief_hash,
        "payload_summary": payload_summary,
        "prev_hash": prev_hash,
        "block_hash": block_hash,
    }


def verify_chain(blocks: list[dict]) -> dict:
    """Walk the ledger and confirm integrity.

    Two independent checks per block:
      1. Recompute block_hash from the block's own fields — catches any mutation
         of a stored field (e.g. someone altering an issued brief's brief_hash).
      2. prev_hash must equal the prior block's block_hash — catches reordering,
         insertion, or deletion of blocks.

    Returns {valid, broken_index, reason}. broken_index is the FIRST block where
    integrity fails (None if valid). An empty ledger is valid (nothing to break).
    """
    if not blocks:
        return {"valid": True, "broken_index": None, "reason": "empty ledger"}

    ordered = sorted(blocks, key=lambda b: b["index"])

    # Genesis checks.
    g = ordered[0]
    if g["index"] != 0:
        return {"valid": False, "broken_index": g["index"], "reason": "missing genesis (index 0)"}
    if g["prev_hash"] != GENESIS_PREV_HASH:
        return {"valid": False, "broken_index": 0, "reason": "genesis prev_hash not zero-hash"}

    prev_hash = None
    for i, b in enumerate(ordered):
        recomputed = compute_block_hash(
            b["index"], b["timestamp"], b["cluster_id"], b["chain_ids"],
            b["brief_hash"], b["payload_summary"], b["prev_hash"],
        )
        if recomputed != b["block_hash"]:
            return {
                "valid": False,
                "broken_index": b["index"],
                "reason": f"block_hash mismatch at index {b['index']} — contents altered",
            }
        if i > 0 and b["prev_hash"] != prev_hash:
            return {
                "valid": False,
                "broken_index": b["index"],
                "reason": f"prev_hash break at index {b['index']} — chain reordered/severed",
            }
        # sequential index check
        if b["index"] != i:
            return {
                "valid": False,
                "broken_index": b["index"],
                "reason": f"non-sequential index at position {i}",
            }
        prev_hash = b["block_hash"]

    return {"valid": True, "broken_index": None, "reason": "chain intact"}


# --- Persistence (thin layer over the audit_ledger SQLite table) -------------


def _block_to_dict(row) -> dict:
    return {
        "index": row.index,
        "timestamp": row.timestamp,
        "cluster_id": row.cluster_id,
        "chain_ids": list(row.chain_ids or []),
        "brief_hash": row.brief_hash,
        "payload_summary": row.payload_summary,
        "prev_hash": row.prev_hash,
        "block_hash": row.block_hash,
    }


def load_chain(session) -> list[dict]:
    from sqlmodel import select

    from backend.models import AuditBlock

    rows = session.exec(select(AuditBlock).order_by(AuditBlock.index)).all()
    return [_block_to_dict(r) for r in rows]


def append_brief_block(
    session,
    cluster_id: int,
    chain_ids: list[int],
    brief_content: str,
    payload_summary: str,
) -> dict:
    """Append a block recording that a brief was issued. Creates genesis first
    if the ledger is empty. Returns the new block as a dict."""
    from backend.models import AuditBlock

    chain = load_chain(session)
    if not chain:
        genesis = make_genesis()
        session.add(AuditBlock(**genesis))
        session.commit()
        chain = [genesis]

    last = chain[-1]
    block = make_block(
        index=last["index"] + 1,
        prev_hash=last["block_hash"],
        cluster_id=cluster_id,
        chain_ids=chain_ids,
        brief_content=brief_content,
        payload_summary=payload_summary,
    )
    session.add(AuditBlock(**block))
    session.commit()
    return block
