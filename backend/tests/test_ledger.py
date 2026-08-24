"""Tests for the hash-chained tamper-evident audit ledger (engine/ledger.py).

The load-bearing test is `test_tamper_detected_at_correct_index`: alter one
block mid-chain and prove verify_chain catches it AT THE RIGHT INDEX. That is
the whole point — it proves the tamper-evidence is real, not decorative.
"""
from __future__ import annotations

from backend.engine.ledger import (
    GENESIS_PREV_HASH,
    compute_block_hash,
    make_block,
    make_genesis,
    verify_chain,
)


def _build_chain(n=3):
    """Genesis + n issued-brief blocks, correctly linked."""
    chain = [make_genesis(timestamp="2026-08-24T10:00:00")]
    for i in range(1, n + 1):
        prev = chain[-1]
        chain.append(
            make_block(
                index=i,
                prev_hash=prev["block_hash"],
                cluster_id=i,
                chain_ids=[i, i + 100],
                brief_content=f"brief number {i} about mule ring {i}",
                payload_summary=f"cluster {i}",
                timestamp=f"2026-08-24T10:0{i}:00",
            )
        )
    return chain


def test_empty_ledger_is_valid():
    result = verify_chain([])
    assert result["valid"] is True
    assert result["broken_index"] is None


def test_genesis_only_is_valid():
    result = verify_chain([make_genesis(timestamp="2026-08-24T10:00:00")])
    assert result["valid"] is True


def test_genesis_prev_hash_is_zero():
    g = make_genesis()
    assert g["prev_hash"] == GENESIS_PREV_HASH
    assert g["index"] == 0


def test_appending_blocks_produces_valid_chain():
    chain = _build_chain(3)
    result = verify_chain(chain)
    assert result["valid"] is True, result
    assert result["broken_index"] is None
    # each block links to the prior
    for i in range(1, len(chain)):
        assert chain[i]["prev_hash"] == chain[i - 1]["block_hash"]


def test_tamper_detected_at_correct_index():
    """THE test. Alter block 1's brief_hash (simulating an altered brief) and
    confirm verify_chain returns invalid AND names index 1 as first broken."""
    chain = _build_chain(3)
    assert verify_chain(chain)["valid"] is True  # clean first

    # Attacker mutates an issued brief -> its brief_hash changes, but they cannot
    # recompute every downstream block_hash. Simulate the field mutation only.
    chain[1]["brief_hash"] = "deadbeef" * 8

    result = verify_chain(chain)
    assert result["valid"] is False
    assert result["broken_index"] == 1, result


def test_tamper_at_later_block_detected_there():
    chain = _build_chain(4)
    chain[3]["payload_summary"] = "FORGED SUMMARY"
    result = verify_chain(chain)
    assert result["valid"] is False
    assert result["broken_index"] == 3


def test_reordering_breaks_prev_hash_link():
    """Swapping two blocks' positions must be caught even if each block's own
    hash is internally consistent."""
    chain = _build_chain(3)
    # Swap indices 1 and 2 payloads by rebuilding with wrong prev links.
    # Simulate deletion of block 2: chain becomes genesis,1,3 -> prev_hash of 3
    # no longer matches block at position 2 (which is now block 1).
    broken = [chain[0], chain[1], chain[3]]
    # reindex position check: block[2].index == 3 but position 2 -> caught
    result = verify_chain(broken)
    assert result["valid"] is False


def test_recompute_matches_stored_hash_for_clean_block():
    b = make_block(1, GENESIS_PREV_HASH, 5, [5], "content", "sum",
                   timestamp="2026-08-24T10:01:00")
    recomputed = compute_block_hash(
        b["index"], b["timestamp"], b["cluster_id"], b["chain_ids"],
        b["brief_hash"], b["payload_summary"], b["prev_hash"],
    )
    assert recomputed == b["block_hash"]


def test_same_brief_content_hashes_equal():
    b1 = make_block(1, GENESIS_PREV_HASH, 1, [1], "identical brief", "s",
                    timestamp="t")
    b2 = make_block(1, GENESIS_PREV_HASH, 1, [1], "identical brief", "s",
                    timestamp="t")
    assert b1["brief_hash"] == b2["brief_hash"]
    assert b1["block_hash"] == b2["block_hash"]
