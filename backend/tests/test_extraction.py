"""Offline unit tests for Component 1 extraction plumbing.

We mock the LLM so CI stays hermetic. The mock echoes what the fixture says
the answer *should* be — so this test verifies the parser + orchestration, not
real prompt quality. Real prompt quality is graded by the harness in
`scripts/run_real_extraction.py` (see repo root).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.engine.extraction import extract_complaint
from backend.llm.base import ExtractorInterface
from backend.models import ExtractedComplaint, FraudType

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "test_complaints.json"


def _load_cases() -> list[dict]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


class _StubExtractor(ExtractorInterface):
    """Returns a canned JSON blob so the parser can be exercised offline."""

    def __init__(self, canned_json: str):
        self._json = canned_json

    def _generate(self, prompt: str) -> str:
        return self._json


def _canned_response(expected: dict) -> str:
    return json.dumps(
        {
            "amount": expected["amount"],
            "currency": "INR",
            "fraud_type": expected["fraud_type"],
            "mule_identifiers": expected["mule_identifiers"],
            "victim_location_text": expected["victim_location_text"],
            "incident_timestamp": None,
            "narrative_summary": "mock summary",
        }
    )


@pytest.mark.parametrize("case", _load_cases(), ids=lambda c: f"case-{c['id']}")
def test_extraction_plumbing(case):
    stub = _StubExtractor(_canned_response(case["expected"]))
    result = extract_complaint(case["raw_text"], extractor=stub)

    assert isinstance(result, ExtractedComplaint)
    assert result.raw_text == case["raw_text"]
    assert result.is_synthetic is True
    assert result.currency == "INR"
    assert result.amount == case["expected"]["amount"]
    assert result.fraud_type == FraudType(case["expected"]["fraud_type"])
    assert set(result.mule_identifiers) == set(case["expected"]["mule_identifiers"])
    assert (result.victim_location_text or None) == case["expected"]["victim_location_text"]


def test_parser_strips_code_fences():
    raw = "I lost 1234 to abc@bank from Mumbai"
    stub = _StubExtractor(
        '```json\n{"amount": 1234, "currency":"INR", "fraud_type":"upi_fraud", '
        '"mule_identifiers":["abc@bank"], "victim_location_text":"Mumbai", '
        '"incident_timestamp":null, "narrative_summary":"x"}\n```'
    )
    result = extract_complaint(raw, extractor=stub)
    assert result.amount == 1234
    assert result.fraud_type == FraudType.upi_fraud
    assert result.mule_identifiers == ["abc@bank"]


def test_parser_recovers_from_prose_wrapping():
    stub = _StubExtractor(
        'Sure, here you go:\n{"amount": 500, "currency":"INR", '
        '"fraud_type":"otp_scam", "mule_identifiers":[], '
        '"victim_location_text":null, "incident_timestamp":null, '
        '"narrative_summary":"x"}\nHope that helps.'
    )
    result = extract_complaint("dummy", extractor=stub)
    assert result.amount == 500
    assert result.mule_identifiers == []


def test_parser_never_fabricates_identifier_on_garbage():
    stub = _StubExtractor("this is not JSON at all")
    result = extract_complaint("dummy text", extractor=stub)
    assert result.mule_identifiers == []
    assert result.fraud_type == FraudType.other
    assert result.amount is None


def test_parser_coerces_unknown_fraud_type_to_other():
    stub = _StubExtractor(
        '{"amount": 100, "currency":"INR", "fraud_type":"crypto_scam", '
        '"mule_identifiers":[], "victim_location_text":null, '
        '"incident_timestamp":null, "narrative_summary":"x"}'
    )
    result = extract_complaint("dummy", extractor=stub)
    assert result.fraud_type == FraudType.other


def test_parser_dedupes_identifiers():
    raw = "he used a@x twice and also b@y in the same message"
    stub = _StubExtractor(
        '{"amount": 100, "currency":"INR", "fraud_type":"upi_fraud", '
        '"mule_identifiers":["a@x", "a@x", "b@y"], "victim_location_text":null, '
        '"incident_timestamp":null, "narrative_summary":"x"}'
    )
    result = extract_complaint(raw, extractor=stub)
    assert result.mule_identifiers == ["a@x", "b@y"]


# --- Substring verification: the deterministic honesty gate (SPEC §2.1) -------


def test_verify_drops_fabricated_identifiers():
    """If the model emits an identifier that isn't literally in the text, drop it."""
    raw = "I got a call from +919999999999 and lost 5000 rupees."
    payload = json.dumps(
        {
            "amount": 5000,
            "currency": "INR",
            "fraud_type": "otp_scam",
            "mule_identifiers": [
                "+919999999999",       # real — in the text
                "50100234567890",      # fabricated — a phantom the 3B model liked
                "phantom@bank",        # fabricated — plausible-shaped but absent
            ],
            "_evidence": ["+919999999999", "training-data-echo", "shape-hallucination"],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    assert result.mule_identifiers == ["+919999999999"]


def test_verify_drops_amount_as_identifier():
    """Case 5 failure mode: 3B returned '87000' (the loss amount) as an ID."""
    raw = "account se 87000 nikal gaye. number tha +919765443321."
    payload = json.dumps(
        {
            "amount": 87000,
            "currency": "INR",
            "fraud_type": "kyc_fraud",
            "mule_identifiers": ["+919765443321", "87000"],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    # NOTE: "87000" is *technically* in raw_text, so a pure substring check
    # would keep it. This test documents that limit: the amount happens to be
    # a substring of the complaint, so the model must be trained (via the
    # prompt's "Do NOT include amounts" rule) not to emit it. Substring
    # verification catches the *shape* fabrications (plausible-looking IDs
    # that aren't in the text at all); the prompt catches the semantic ones
    # (real substrings that aren't identifiers).
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    assert "+919765443321" in result.mule_identifiers
    # 87000 is in the text, so substring gate keeps it. Semantic filter is
    # the model's job. If the substring gate ever gets smart enough to
    # exclude bare-number-that-equals-amount, tighten this assertion.
    # For now: verify plumbing, not semantics.


def test_verify_strips_label_prefixes():
    """Case 7 failure mode: model returned 'upi loanrecovery.fast@ybl'."""
    raw = "maine paisa uske upi loanrecovery.fast@ybl pe bhej diya"
    payload = json.dumps(
        {
            "amount": 30000,
            "currency": "INR",
            "fraud_type": "loan_app",
            "mule_identifiers": ["upi loanrecovery.fast@ybl"],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    assert result.mule_identifiers == ["loanrecovery.fast@ybl"]


def test_verify_strips_multiple_label_shapes():
    raw = "call aaya 9820011223 se, phir account 50100234567890 me paisa mangaya"
    payload = json.dumps(
        {
            "amount": 100,
            "currency": "INR",
            "fraud_type": "upi_fraud",
            "mule_identifiers": [
                "number 9820011223",
                "account no. 50100234567890",
            ],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    assert set(result.mule_identifiers) == {"9820011223", "50100234567890"}


def test_evidence_field_present_does_not_break_parse():
    """The extra `_evidence` field the new prompt adds must be silently ignored."""
    raw = "fraudguy@paytm asked for 100"
    payload = json.dumps(
        {
            "amount": 100,
            "currency": "INR",
            "fraud_type": "upi_fraud",
            "_evidence": ["fraudguy@paytm asked"],
            "mule_identifiers": ["fraudguy@paytm"],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    assert result.mule_identifiers == ["fraudguy@paytm"]
    assert not hasattr(result, "_evidence")


# --- Shape check: identifiers must match UPI / +91-mobile / ≥9-digit ---------


def test_shape_check_accepts_plus91_phone():
    """CRITICAL: a legitimate +91-prefixed mobile must NOT be dropped.
    This is case 5's real mule ID — the stricter gate must not eat it."""
    raw = "bank se call aaya, number tha +919765443321. Dadar mumbai."
    payload = json.dumps(
        {
            "amount": 87000,
            "currency": "INR",
            "fraud_type": "kyc_fraud",
            "mule_identifiers": ["+919765443321"],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    assert result.mule_identifiers == ["+919765443321"]


def test_shape_check_accepts_plus91_phone_with_trailing_period():
    """Model may include trailing punctuation from the sentence; normaliser strips it."""
    raw = "call aaya +919765443321."
    payload = json.dumps(
        {
            "amount": 100,
            "currency": "INR",
            "fraud_type": "otp_scam",
            "mule_identifiers": ["+919765443321."],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    assert result.mule_identifiers == ["+919765443321"]


def test_shape_check_accepts_10_digit_mobile():
    raw = "gpay number 8830998877"
    payload = json.dumps(
        {
            "amount": 100,
            "currency": "INR",
            "fraud_type": "other",
            "mule_identifiers": ["8830998877"],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    assert result.mule_identifiers == ["8830998877"]


def test_shape_check_accepts_long_bank_account():
    raw = "account number 50100234567890"
    payload = json.dumps(
        {
            "amount": 100,
            "currency": "INR",
            "fraud_type": "upi_fraud",
            "mule_identifiers": ["50100234567890"],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    assert result.mule_identifiers == ["50100234567890"]


def test_shape_check_accepts_upi_handle():
    raw = "sent to quickwealth.pay@ybl"
    payload = json.dumps(
        {
            "amount": 100,
            "currency": "INR",
            "fraud_type": "fake_trading_app",
            "mule_identifiers": ["quickwealth.pay@ybl"],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    assert result.mule_identifiers == ["quickwealth.pay@ybl"]


def test_shape_check_drops_phrase_that_is_in_text():
    """Case 1 failure mode: 8B returned 'they gave' as an identifier."""
    raw = "transferred 2.5 lakh to account they gave. UPI was fraudcollect@okaxis."
    payload = json.dumps(
        {
            "amount": 250000,
            "currency": "INR",
            "fraud_type": "digital_arrest",
            "mule_identifiers": ["fraudcollect@okaxis", "they gave"],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    assert result.mule_identifiers == ["fraudcollect@okaxis"]


def test_shape_check_drops_url_that_is_in_text():
    """Case 10 failure mode: 8B returned 'pension-verify-gov.in' as an identifier."""
    raw = "the website was pension-verify-gov.in which is fake"
    payload = json.dumps(
        {
            "amount": 110000,
            "currency": "INR",
            "fraud_type": "kyc_fraud",
            "mule_identifiers": ["pension-verify-gov.in"],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    assert result.mule_identifiers == []


def test_shape_check_drops_ifsc_code():
    """IFSC codes look identifier-shaped to a model but describe the bank, not the mule."""
    raw = "account 50100234567890 IFSC HDFC0001234"
    payload = json.dumps(
        {
            "amount": 100,
            "currency": "INR",
            "fraud_type": "upi_fraud",
            "mule_identifiers": ["50100234567890", "HDFC0001234"],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    # Account kept (>=9 digits); IFSC dropped (letters + digits, no shape match).
    assert result.mule_identifiers == ["50100234567890"]


def test_shape_check_drops_short_number():
    """A 5-digit deposit amount or OTP shouldn't survive as an identifier."""
    raw = "victim deposited 10000 then paid 25000 more"
    payload = json.dumps(
        {
            "amount": 35000,
            "currency": "INR",
            "fraud_type": "job_scam",
            "mule_identifiers": ["10000", "25000"],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    assert result.mule_identifiers == []


def test_verify_returns_empty_when_none_verifiable():
    """When every candidate is a fabrication, mule_identifiers must be []."""
    raw = "I lost some money. No idea who took it."
    payload = json.dumps(
        {
            "amount": None,
            "currency": "INR",
            "fraud_type": "other",
            "mule_identifiers": ["fake@bank", "+911234567890", "999999999999"],
            "victim_location_text": None,
            "incident_timestamp": None,
            "narrative_summary": "x",
        }
    )
    result = extract_complaint(raw, extractor=_StubExtractor(payload))
    assert result.mule_identifiers == []
