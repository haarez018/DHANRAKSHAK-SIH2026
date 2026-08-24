"""Deterministic tests for Component 2 — Linking (SPEC §6).

Covers:
  - the §6 seeded case: 14 complaints sharing 2 UPI IDs -> exactly 2 chains;
  - decoy separation: 1-character-different mules must NOT merge (precision);
  - noise rejection: same fraud_type + same area but no shared mule -> no chain;
  - chain roll-up correctness (member_count, total_amount, earliest/latest);
  - weak links are annotation only and never form a chain.

All hermetic — plain dicts, no LLM, no DB.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from backend.engine.linking import compute_weak_links, find_chains

BASE = datetime(2026, 8, 24, 12, 0, 0)


def _complaint(cid, mules, fraud_type="upi_fraud", area="Andheri, Mumbai",
               amount=1000.0, hours_ago=0):
    return {
        "id": cid,
        "mule_identifiers": list(mules),
        "fraud_type": fraud_type,
        "victim_location_text": area,
        "amount": amount,
        "incident_timestamp": (BASE - timedelta(hours=hours_ago)).isoformat(),
    }


# --- §6 seeded case ----------------------------------------------------------


def test_fourteen_complaints_two_upis_form_two_chains():
    """SPEC §6 done-when: 14 complaints share 2 UPI IDs -> expected grouping."""
    upi_a, upi_b = "muleA@okaxis", "muleB@ybl"
    complaints = [_complaint(i, [upi_a]) for i in range(1, 8)]       # 7 share A
    complaints += [_complaint(i, [upi_b]) for i in range(8, 15)]     # 7 share B

    chains = find_chains(complaints, min_size=2)

    assert len(chains) == 2
    by_size = sorted(chains, key=lambda c: min(c.complaint_ids))
    assert by_size[0].complaint_ids == list(range(1, 8))
    assert by_size[0].shared_identifiers == [upi_a]
    assert by_size[0].member_count == 7
    assert by_size[1].complaint_ids == list(range(8, 15))
    assert by_size[1].shared_identifiers == [upi_b]
    assert by_size[1].member_count == 7


def test_bridging_complaint_merges_two_upis_into_one_chain():
    """A complaint carrying BOTH UPIs bridges the two groups into one chain."""
    upi_a, upi_b = "muleA@okaxis", "muleB@ybl"
    complaints = [_complaint(i, [upi_a]) for i in range(1, 5)]
    complaints += [_complaint(i, [upi_b]) for i in range(5, 9)]
    complaints.append(_complaint(9, [upi_a, upi_b]))  # bridge

    chains = find_chains(complaints, min_size=2)

    assert len(chains) == 1
    assert chains[0].member_count == 9
    assert set(chains[0].shared_identifiers) == {upi_a, upi_b}


# --- Precision: decoy separation --------------------------------------------


def test_near_miss_upi_decoys_stay_separate():
    """quickwealth.pay@ybl vs quickwealth.pays@ybl differ by one char -> 2 chains.
    Exact-match only; any substring/fuzzy logic would collapse these."""
    real, decoy = "quickwealth.pay@ybl", "quickwealth.pays@ybl"
    complaints = [_complaint(i, [real], area="Hinjewadi, Pune",
                             fraud_type="fake_trading_app") for i in range(1, 6)]
    complaints += [_complaint(i, [decoy], area="Hinjewadi, Pune",
                              fraud_type="fake_trading_app") for i in range(6, 9)]

    chains = find_chains(complaints, min_size=2)

    assert len(chains) == 2
    groups = {frozenset(c.complaint_ids) for c in chains}
    assert frozenset(range(1, 6)) in groups
    assert frozenset(range(6, 9)) in groups
    # No chain contains BOTH identifiers.
    for c in chains:
        assert not {real, decoy}.issubset(set(c.shared_identifiers))


def test_near_miss_phone_decoys_stay_separate():
    """9820011223 vs 9820011232 (transposed digits) must not merge."""
    real, decoy = "9820011223", "9820011232"
    complaints = [_complaint(i, [real], fraud_type="upi_fraud", area="Dadar, Mumbai")
                  for i in range(1, 4)]
    complaints += [_complaint(i, [decoy], fraud_type="upi_fraud", area="Dadar, Mumbai")
                   for i in range(4, 7)]

    chains = find_chains(complaints, min_size=2)

    assert len(chains) == 2
    for c in chains:
        assert len(c.shared_identifiers) == 1


# --- Precision: noise rejection ---------------------------------------------


def test_same_area_same_type_no_shared_mule_does_not_form_chain():
    """Geographic + MO proximity alone must not create a chain (no shared mule)."""
    complaints = [
        _complaint(1, ["a@okaxis"], fraud_type="kyc_fraud", area="Thane, Thane"),
        _complaint(2, ["b@ybl"], fraud_type="kyc_fraud", area="Thane, Thane"),
        _complaint(3, ["c@paytm"], fraud_type="kyc_fraud", area="Thane, Thane"),
    ]
    chains = find_chains(complaints, min_size=2)
    assert chains == []  # each is a singleton; nothing to link


def test_singleton_mule_is_not_a_chain():
    complaints = [
        _complaint(1, ["solo@okaxis"]),
        _complaint(2, ["other@ybl"]),
        _complaint(3, []),  # no identifier at all
    ]
    assert find_chains(complaints, min_size=2) == []


# --- Roll-up correctness -----------------------------------------------------


def test_chain_rollup_amount_count_and_timespan():
    mule = "shared@okaxis"
    complaints = [
        _complaint(1, [mule], amount=1000.0, hours_ago=70),  # earliest
        _complaint(2, [mule], amount=2500.0, hours_ago=10),
        _complaint(3, [mule], amount=500.0, hours_ago=1),    # latest
    ]
    chains = find_chains(complaints, min_size=2)
    assert len(chains) == 1
    c = chains[0]
    assert c.member_count == 3
    assert c.total_amount == 4000.0
    assert c.earliest == BASE - timedelta(hours=70)
    assert c.latest == BASE - timedelta(hours=1)


def test_chains_sorted_by_size_then_amount():
    big = [_complaint(i, ["big@okaxis"], amount=100.0) for i in range(1, 6)]   # 5
    small_rich = [_complaint(i, ["rich@ybl"], amount=9999.0) for i in range(6, 8)]  # 2
    chains = find_chains(big + small_rich, min_size=2)
    assert [c.member_count for c in chains] == [5, 2]
    assert chains[0].chain_id == 1


# --- Weak links are annotation only -----------------------------------------


def test_weak_links_do_not_appear_as_chains():
    """Two complaints, same type + area + time, different mules: weak-linked but
    NOT a chain."""
    complaints = [
        _complaint(1, ["x@okaxis"], fraud_type="otp_scam", area="Nashik", hours_ago=1),
        _complaint(2, ["y@ybl"], fraud_type="otp_scam", area="Nashik", hours_ago=2),
    ]
    assert find_chains(complaints, min_size=2) == []
    weak = compute_weak_links(complaints)
    assert len(weak) == 1
    assert {weak[0]["a"], weak[0]["b"]} == {1, 2}


def test_weak_links_skip_pairs_that_are_strongly_linked():
    """If two complaints share a mule, they are a strong link, not a weak one."""
    mule = "shared@okaxis"
    complaints = [
        _complaint(1, [mule], fraud_type="otp_scam", area="Nashik", hours_ago=1),
        _complaint(2, [mule], fraud_type="otp_scam", area="Nashik", hours_ago=2),
    ]
    assert compute_weak_links(complaints) == []


# --- Full synthetic dataset (integration, deterministic on seed 42) ----------


def _load_dataset():
    path = Path("data/synthetic_complaints.json")
    return json.loads(path.read_text(encoding="utf-8"))["complaints"]


def test_synthetic_dataset_recovers_three_named_chains():
    complaints = _load_dataset()
    tag = {c["id"]: c["_gen_tag"] for c in complaints}
    chains = find_chains(complaints, min_size=2)

    # The three big chains, identified by dominant tag, recovered at full size.
    def pure_chain_of_size(n, expected_tag):
        for c in chains:
            if c.member_count == n and all(
                tag[i] == expected_tag for i in c.complaint_ids
            ):
                return True
        return False

    assert pure_chain_of_size(26, "chain:A_large_stale")
    assert pure_chain_of_size(18, "chain:C_medium_diffuse")
    assert pure_chain_of_size(9, "chain:B_small_hot")


def test_synthetic_dataset_keeps_decoys_separate():
    complaints = _load_dataset()
    chains = find_chains(complaints, min_size=2)

    def chain_ids_for_mule(mule):
        found = set()
        for c in chains:
            if any(
                mule in (x["mule_identifiers"] or [])
                for x in complaints
                if x["id"] in c.complaint_ids
            ):
                found.add(c.chain_id)
        return found

    for real, decoy in [
        ("quickwealth.pay@ybl", "quickwealth.pays@ybl"),
        ("9820011223", "9820011232"),
    ]:
        real_chains = chain_ids_for_mule(real)
        decoy_chains = chain_ids_for_mule(decoy)
        assert real_chains, f"{real} should be in a chain"
        assert decoy_chains, f"{decoy} should be in a chain"
        assert real_chains.isdisjoint(decoy_chains), (
            f"{real} and {decoy} merged into the same chain — precision failure"
        )


def test_synthetic_dataset_does_not_absorb_noise():
    complaints = _load_dataset()
    chains = find_chains(complaints, min_size=2)
    noise_ids = {c["id"] for c in complaints if c["_gen_tag"] == "same_area_noise"}
    chained_ids = {i for c in chains for i in c.complaint_ids}
    assert noise_ids.isdisjoint(chained_ids), "same-area noise leaked into a chain"
