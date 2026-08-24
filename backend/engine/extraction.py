"""Component 1 — Extraction (SPEC §6).

Builds the LLM prompt, calls the configured backend, parses the raw response
robustly into an ExtractedComplaint. Never fabricates a mule identifier and
never force-fits a fraud_type — see SPEC §2 (honesty constraints).
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any, Optional

from backend.models import ExtractedComplaint, FraudType

logger = logging.getLogger(__name__)

# --- Prompt ------------------------------------------------------------------

EXTRACTION_PROMPT = """You are a strict JSON extraction engine for Indian cybercrime complaints filed with a state cyber-cell.

You will receive raw complaint text. Text may be Hinglish (Hindi words in Roman script mixed with English), casual, ungrammatical, or contain typos. It may use Indian numbering (lakh = 100000, hazaar = 1000, comma groups like 1,10,000 = 110000).

Return EXACTLY ONE JSON object. No prose. No markdown. No code fences. No explanation. Only the JSON.

Schema (every field required; use null / [] where a rule allows it):
{
  "amount": integer_rupees_or_null,
  "currency": "INR",
  "fraud_type": one of ["digital_arrest","upi_fraud","investment_scam","fake_trading_app","loan_app","otp_scam","kyc_fraud","job_scam","other"],
  "_evidence": [strings — verbatim substrings from the complaint proving each identifier is real],
  "mule_identifiers": [strings — same order as _evidence, one identifier per evidence entry],
  "victim_location_text": "Area, City" or null,
  "incident_timestamp": ISO_8601_string_or_null,
  "narrative_summary": one_short_factual_sentence
}

Rules (obey strictly):

AMOUNT — total the victim actually LOST, as a plain integer of rupees.
  Convert Indian numbering:
    "2.5 lakh"          -> 250000
    "3.5 lakh"          -> 350000
    "50 hazaar" / "50 thousand" -> 50000
    "8 lakh 50 thousand"        -> 850000
    "1,10,000"          -> 110000
    "forty thousand"    -> 40000
    "Rs 12,500"         -> 12500
  If the narrative shows running totals ("pehle 50 hazaar dala, phir 3 lakh, total 3.5 lakh"),
    return the TOTAL LOSS (350000), NOT the intermediate deposits.
  If the narrative mentions a decoy amount ("refund of 1299") alongside the real loss ("66,000 rupees debited"),
    return the LOSS (66000), NEVER the decoy.
  If truly unclear, return null. Do not guess.

MULE_IDENTIFIERS — list every identifier that money went TO or that the fraudster used to contact the victim.
  Include:
    - UPI handles: contain "@" (e.g. "fraudcollect@okaxis", "quickwealth.pay@ybl", "amzn.refund@okhdfcbank")
    - Bank account numbers: 9 or more consecutive digits (e.g. "50100234567890")
    - Phone numbers: 10-digit Indian mobile ("9820011223", "8830998877") or with country code ("+919765443321")
  Do NOT include (these are common fabrications — do not emit any of them):
    - IFSC codes (e.g. "HDFC0001234") — describe the bank, not the mule
    - Website / domain URLs (e.g. "pension-verify-gov.in")
    - Amounts of money (e.g. "87000" is a loss amount, NOT an identifier)
    - OTPs, transaction IDs, order numbers, reference numbers
    - Everyday words, city names, or the victim's location (e.g. "bhai", "aurangabad")
    - The victim's own contact info

  EVIDENCE STEP — mandatory. This is how honesty is enforced.
    For every identifier you plan to include, first put the EXACT verbatim substring
    from the complaint text where you found it into the "_evidence" array. Then include
    the identifier in "mule_identifiers" ONLY IF that verbatim substring is literally
    in the complaint. If you cannot cite a verbatim substring, DO NOT include the
    identifier. Empty list ([]) is a correct answer when the complaint contains no
    identifier. Inventing one is a serious failure.

  STRIP LABEL WORDS from the identifier itself.
    If the text says "upi id fraudcollect@okaxis", the identifier is
    "fraudcollect@okaxis" — NOT "upi id fraudcollect@okaxis", NOT "upi fraudcollect@okaxis".
    Same for "number", "mobile", "phone", "account", "acct", "a/c".

  Return each identifier exactly as it appears in the text (do not add or strip "+91",
  do not lowercase UPI handles).

FRAUD_TYPE — pick the closest match from the enum ONLY.
  Definitions:
    digital_arrest    — impersonation of CBI / police / TRAI / customs; video-call detention; "digital arrest"; parcel-with-drugs / money-laundering framings
    upi_fraud         — fake bill or payment link (electricity disconnection, water, courier, tax refund)
    investment_scam   — generic guaranteed-return promise WITHOUT a named app
    fake_trading_app  — NAMED trading/investment app, fake profits shown, withdrawal blocked
    loan_app          — instant-loan app that harvested contacts/photos; blackmail, morphed photos, recovery-agent extortion
    otp_scam          — victim was tricked into sharing an OTP (refund pretext, delivery pretext, etc.)
    kyc_fraud         — fake KYC update, AnyDesk / screen-share install, card-detail entry on a fake "verify" website
    job_scam          — fake part-time / task-based work (like/subscribe for money) that requires a deposit to unlock "premium" tasks
    other             — does not clearly match any of the above (e.g. lottery / scratch-card processing fees)
  If genuinely ambiguous, return "other". Do not force-fit.

VICTIM_LOCATION_TEXT — the area or neighbourhood + city if given, normalised to "Area, City".
  Examples: "Andheri, Mumbai", "Hinjewadi, Pune", "Vashi, Navi Mumbai", "Kothrud, Pune".
  If only the city is given: just the city (e.g. "Nashik", "Nagpur", "Aurangabad").
  If nothing given: null.

INCIDENT_TIMESTAMP — ISO 8601 string only if the text states a specific date or date+time. Casual phrases like "yesterday around 3pm" without an anchor date -> null.

NARRATIVE_SUMMARY — one short factual sentence describing what happened (max ~30 words). No embellishment.

Complaint text:
<<<
{complaint_text}
>>>

Output ONLY the JSON object.
"""


def build_prompt(complaint_text: str) -> str:
    """Slot the complaint into the prompt template."""
    return EXTRACTION_PROMPT.replace("{complaint_text}", complaint_text)


# --- Robust parse ------------------------------------------------------------

_VALID_FRAUD_TYPES = {t.value for t in FraudType}


def _extract_json_object(raw: str) -> dict:
    """Find and json.loads the first plausible JSON object in raw LLM output.

    Handles: bare JSON, ```json fences```, prose before/after JSON, or a
    single top-level object embedded in explanation.
    """
    if not raw:
        return {}

    text = raw.strip()

    # Strip ```json ... ``` or ``` ... ``` fences if present.
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```\s*$", text, flags=re.DOTALL)
    if fence:
        text = fence.group(1).strip()

    # Try direct parse first.
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {}
    except json.JSONDecodeError:
        pass

    # Fallback: first '{' to last '}'.
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            return obj if isinstance(obj, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _coerce_amount(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = re.sub(r"[^\d.\-]", "", value)
        if not cleaned:
            return None
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def _coerce_ids(value: Any) -> list[str]:
    """Shape-only: dict -> list-of-non-empty-strings. Substring verification is
    a separate step (`_verify_identifiers`) so we can log what was dropped."""
    if not isinstance(value, list):
        return []
    return [str(x).strip() for x in value if str(x).strip()]


# Label prefixes the LLM sometimes glues onto an identifier ("upi fraud@x").
# Longest-first so "upi id " wins over "upi ".
_LABEL_PREFIXES = (
    "upi id: ", "upi id:", "upi id ",
    "upi handle: ", "upi handle:", "upi handle ",
    "upi: ", "upi:", "upi ",
    "phone no: ", "phone no:", "phone no ",
    "phone: ", "phone:", "phone ",
    "mobile: ", "mobile:", "mobile ",
    "number: ", "number:", "number ",
    "no. ", "no.", "no ",
    "account no.: ", "account no.:", "account no. ", "account no.",
    "account no: ", "account no:", "account no ",
    "account: ", "account:", "account ",
    "acct no. ", "acct no.", "acct: ", "acct:", "acct ",
    "a/c no. ", "a/c no.", "a/c: ", "a/c:", "a/c ",
)


_TRAILING_PUNCT = ".,;:!?\"'"


def _normalize_id(raw: str) -> str:
    """Strip label prefix + trailing sentence punctuation the LLM may glue on."""
    t = raw.strip().rstrip(_TRAILING_PUNCT)
    lower = t.lower()
    for prefix in _LABEL_PREFIXES:
        if lower.startswith(prefix):
            return t[len(prefix):].strip().rstrip(_TRAILING_PUNCT)
    return t


# Identifier shapes we recognise. If a candidate does not match one of these,
# it is not an identifier no matter how confidently the model reports it.
_RE_PHONE_PLUS91 = re.compile(r"^\+91\d{10}$")
_RE_DIGITS_9_PLUS = re.compile(r"^\d{9,}$")  # covers 10-digit mobiles + accounts


def _is_identifier_shape(s: str) -> bool:
    """SPEC §6 mule_identifier shapes: UPI (has '@') / +91 mobile / ≥9 digits.

    Bank accounts are ≥9 consecutive digits (covers the 10-digit mobile case
    too, which is fine — a 10-digit run is a valid identifier either way).
    """
    if not s:
        return False
    if "@" in s:
        return True
    if _RE_PHONE_PLUS91.match(s):
        return True
    if _RE_DIGITS_9_PLUS.match(s):
        return True
    return False


def _verify_identifiers(candidates: list[str], raw_text: str) -> list[str]:
    """Deterministic honesty gate (SPEC §2.1).

    Two conditions, both required — enforced in code so the guarantee holds
    across every model swap for the life of the project:
      1. Literal substring — must appear in raw_text (case-insensitive).
      2. Identifier shape — must match UPI / +91-mobile / ≥9-digit pattern.

    Everything else is dropped and logged. Dedupes; strips label prefixes and
    trailing punctuation first so a legitimate "+919765443321." from the model
    is normalised to "+919765443321" and still passes.
    """
    raw_lower = raw_text.lower()
    kept: list[str] = []
    seen: set[str] = set()
    dropped: list[str] = []
    for candidate in candidates:
        norm = _normalize_id(candidate)
        if not norm:
            continue
        key = norm.lower()
        if key in seen:
            continue
        if key in raw_lower and _is_identifier_shape(norm):
            kept.append(norm)
            seen.add(key)
        else:
            dropped.append(candidate)
    if dropped:
        logger.info(
            "extraction: dropped %d unverified identifier(s): %s",
            len(dropped),
            dropped,
        )
    return kept


def _coerce_fraud_type(value: Any) -> FraudType:
    raw = str(value or "other").lower().strip()
    if raw not in _VALID_FRAUD_TYPES:
        return FraudType.other
    return FraudType(raw)


def _coerce_timestamp(value: Any) -> Optional[datetime]:
    if not value:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        # Accept trailing 'Z' as UTC.
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_response(raw: str, original_text: str) -> ExtractedComplaint:
    """Turn a raw LLM string into an ExtractedComplaint. Never raises on bad input."""
    data = _extract_json_object(raw)
    verified_ids = _verify_identifiers(
        _coerce_ids(data.get("mule_identifiers")),
        original_text,
    )
    return ExtractedComplaint(
        raw_text=original_text,
        amount=_coerce_amount(data.get("amount")),
        currency=str(data.get("currency") or "INR").upper()[:8] or "INR",
        fraud_type=_coerce_fraud_type(data.get("fraud_type")),
        mule_identifiers=verified_ids,
        victim_location_text=(
            str(data["victim_location_text"]).strip()
            if data.get("victim_location_text")
            else None
        ),
        incident_timestamp=_coerce_timestamp(data.get("incident_timestamp")),
        narrative_summary=str(data.get("narrative_summary") or "")[:280],
        is_synthetic=True,
    )


# --- Orchestration -----------------------------------------------------------


def extract_complaint(text: str, extractor) -> ExtractedComplaint:
    """Full pipeline: build prompt, call extractor._generate, parse result.

    `extractor` must expose `_generate(prompt: str) -> str`. Tests inject a mock;
    prod code passes an OllamaExtractor or ClaudeExtractor from `backend.llm`.
    """
    prompt = build_prompt(text)
    raw = extractor._generate(prompt)
    return parse_response(raw, text)
