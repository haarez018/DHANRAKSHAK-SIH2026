"""Tests for the amount_narrative_mismatch flag (SPEC §8)."""
from __future__ import annotations

from backend.engine.flags import (
    AMOUNT_NARRATIVE_MISMATCH,
    amount_matches_narrative,
    compute_flags,
)


def test_case7_mismatch_is_flagged():
    """Case 7: amount=300000 but the narrative says 'Rs 30,000'."""
    narrative = "Victim took a loan from an instant loan app, gave recovery agent Rs 30,000"
    assert not amount_matches_narrative(300000, narrative)
    assert AMOUNT_NARRATIVE_MISMATCH in compute_flags(300000, narrative)


def test_matching_amount_is_not_flagged():
    narrative = "Victim lost Rs 30,000 to a recovery agent"
    assert amount_matches_narrative(30000, narrative)
    assert compute_flags(30000, narrative) == []


def test_lakh_wording_matches():
    assert amount_matches_narrative(250000, "transferred 2.5 lakh out of fear")
    assert amount_matches_narrative(850000, "made me transfer 8.5 lakh rupees")


def test_no_number_in_narrative_is_not_a_mismatch():
    assert amount_matches_narrative(50000, "victim was tricked in a KYC scam")
    assert compute_flags(50000, "victim was tricked in a KYC scam") == []


def test_none_amount_never_flags():
    assert amount_matches_narrative(None, "lost 5 lakh")
    assert compute_flags(None, "lost 5 lakh") == []


def test_comma_grouped_indian_number_matches():
    assert amount_matches_narrative(110000, "1,10,000 gone across three swipes")


def test_small_decoy_number_ignored():
    """A refund/OTP-like small number in the narrative shouldn't force a mismatch
    against a large real amount when the real amount is also present."""
    assert amount_matches_narrative(66000, "read OTP to process refund of 1299, lost 66,000")
