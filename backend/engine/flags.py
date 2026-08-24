"""Data-quality flags surfaced for a human, never silently corrected (SPEC §8).

`amount_narrative_mismatch`: the extracted `amount` disagrees with the numeric
value(s) written in `narrative_summary`. Case 7 from the extraction fixtures is
the first customer — the 8B model returned amount=300000 while its own summary
said "Rs 30,000". We flag the conflict; a human decides which is right.
"""
from __future__ import annotations

import re

AMOUNT_NARRATIVE_MISMATCH = "amount_narrative_mismatch"

# Indian-numbering words -> multiplier.
_MULTIPLIERS = {
    "lakh": 100_000,
    "lakhs": 100_000,
    "lac": 100_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
    "thousand": 1_000,
    "hazaar": 1_000,
    "hazar": 1_000,
    "k": 1_000,
}


def _numbers_in(text: str) -> list[float]:
    """Extract plausible rupee amounts from free text.

    Handles: comma-grouped (1,10,000), decimals with unit words (2.5 lakh),
    and bare integers >= 1000 (to avoid matching OTP-like small ints).
    """
    if not text:
        return []
    t = text.lower().replace("₹", " ").replace("rs.", " ").replace("rs ", " ")
    found: list[float] = []

    # "<num> <unit>" e.g. "2.5 lakh", "30 thousand", "8.5 lakh"
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(lakhs?|lac|crores?|thousand|hazaar|hazar|k)\b", t):
        val = float(m.group(1)) * _MULTIPLIERS[m.group(2)]
        found.append(val)

    # comma-grouped or bare integers (strip the unit-word matches already found
    # by removing them first would be complex; instead collect all and dedupe by
    # magnitude below).
    for m in re.finditer(r"\d[\d,]{2,}", t):
        digits = m.group(0).replace(",", "")
        if digits.isdigit():
            n = float(digits)
            if n >= 1000:  # ignore small ints (OTPs, order counts)
                found.append(n)

    return found


def amount_matches_narrative(amount: float | None, narrative: str,
                             rel_tol: float = 0.02) -> bool:
    """True if `amount` is consistent with a number in the narrative (or the
    narrative names no amount to check against)."""
    if amount is None:
        return True  # nothing to contradict
    nums = _numbers_in(narrative)
    if not nums:
        return True  # narrative gives no figure -> can't be a mismatch
    for n in nums:
        if n == 0:
            continue
        if abs(n - amount) <= rel_tol * max(n, amount):
            return True
    return False


def compute_flags(amount: float | None, narrative: str) -> list[str]:
    flags: list[str] = []
    if not amount_matches_narrative(amount, narrative):
        flags.append(AMOUNT_NARRATIVE_MISMATCH)
    return flags
