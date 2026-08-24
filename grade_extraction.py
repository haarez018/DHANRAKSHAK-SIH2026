"""Dev grader: run the extractor against the 10-complaint fixture and print a
per-case pass/fail table plus each raw model response. Not the automated test
suite (that's backend/tests/test_extraction.py, offline). This calls a live
backend so you can eyeball actual prompt quality.

Usage (from repo root, .venv active):
    python grade_extraction.py                # uses LLM_BACKEND from .env
    python grade_extraction.py --model llama3.1:8b
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import time
from pathlib import Path

# Windows consoles default to cp1252; complaint text and raw model output
# contain ₹ and other non-cp1252 chars. Reopen stdout as UTF-8.
try:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, str(Path(__file__).parent))

from backend.config import settings  # noqa: E402
from backend.engine.extraction import build_prompt, parse_response  # noqa: E402


FIXTURE = Path("backend/tests/fixtures/test_complaints.json")


def _make_extractor(model_override: str | None):
    if settings.llm_backend == "ollama":
        from backend.llm.ollama_extractor import OllamaExtractor

        return OllamaExtractor(model=model_override or settings.ollama_model), (
            f"Ollama @ {settings.ollama_url} — model {model_override or settings.ollama_model}"
        )
    if settings.llm_backend == "claude":
        from backend.llm.claude_extractor import ClaudeExtractor

        return ClaudeExtractor(model=model_override or settings.anthropic_model), (
            f"Claude — model {model_override or settings.anthropic_model}"
        )
    raise SystemExit(f"Unknown LLM_BACKEND={settings.llm_backend!r}")


def _grade_case(expected: dict, got) -> dict:
    exp_ids = set(expected["mule_identifiers"])
    got_ids = set(got.mule_identifiers)
    missing = exp_ids - got_ids
    fabricated = got_ids - exp_ids
    return {
        "amount_ok": got.amount == expected["amount"],
        "type_ok": got.fraud_type.value == expected["fraud_type"],
        "ids_ok": not missing and not fabricated,
        "missing_ids": sorted(missing),
        "fabricated_ids": sorted(fabricated),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None, help="Override the model name.")
    args = ap.parse_args()

    extractor, banner = _make_extractor(args.model)
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))

    print(f"\n=== REAL EXTRACTION RUN — {banner} ===\n")

    rows = []
    for case in cases:
        cid = case["id"]
        text = case["raw_text"]
        expected = case["expected"]

        prompt = build_prompt(text)
        t0 = time.time()
        try:
            raw = extractor._generate(prompt)
            elapsed = time.time() - t0
        except Exception as e:
            print(f"--- case {cid} — REQUEST FAILED ({e.__class__.__name__}: {e})")
            rows.append({"id": cid, "grade": None, "elapsed": 0})
            continue

        parsed = parse_response(raw, text)
        grade = _grade_case(expected, parsed)

        print(f"--- case {cid} ({elapsed:.1f}s) ---------------------------------")
        print(f"expected: amount={expected['amount']}  type={expected['fraud_type']}  "
              f"ids={expected['mule_identifiers']}")
        print(f"got:      amount={parsed.amount}  type={parsed.fraud_type.value}  "
              f"ids={parsed.mule_identifiers}")
        print("grade:    "
              f"amount={'OK' if grade['amount_ok'] else 'FAIL'}  "
              f"type={'OK' if grade['type_ok'] else 'FAIL'}  "
              f"ids={'OK' if grade['ids_ok'] else 'FAIL'}"
              + (f"  missing={grade['missing_ids']}" if grade['missing_ids'] else "")
              + (f"  fabricated={grade['fabricated_ids']}" if grade['fabricated_ids'] else ""))
        print(f"raw:      {raw.strip()[:800]}")
        print()

        rows.append({"id": cid, "grade": grade, "elapsed": elapsed})

    # Summary
    print("=== SUMMARY ===")
    print(f"{'id':>3}  {'amount':^7}  {'type':^7}  {'ids':^7}  {'time':>6}")
    a_ok = t_ok = i_ok = 0
    for row in rows:
        cid = row["id"]
        g = row["grade"]
        if g is None:
            print(f"{cid:>3}  {'ERR':^7}  {'ERR':^7}  {'ERR':^7}  {'--':>6}")
            continue
        print(
            f"{cid:>3}  "
            f"{('OK' if g['amount_ok'] else 'FAIL'):^7}  "
            f"{('OK' if g['type_ok'] else 'FAIL'):^7}  "
            f"{('OK' if g['ids_ok'] else 'FAIL'):^7}  "
            f"{row['elapsed']:>5.1f}s"
        )
        a_ok += int(g["amount_ok"])
        t_ok += int(g["type_ok"])
        i_ok += int(g["ids_ok"])
    n = len(rows)
    print(f"\ntotals: amount {a_ok}/{n}  type {t_ok}/{n}  ids {i_ok}/{n}")


if __name__ == "__main__":
    main()
