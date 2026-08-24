"""Anthropic Claude backend for extraction.

Uses the Messages API via httpx (spec §3 pins httpx, not the anthropic SDK).
Temperature 0. System message instructs strict-JSON output.
"""
from __future__ import annotations

import httpx

from backend.config import settings
from backend.llm.base import ExtractorInterface

_API_URL = "https://api.anthropic.com/v1/messages"
_API_VERSION = "2023-06-01"

_SYSTEM = (
    "You are a strict JSON extraction engine. Respond with exactly one JSON "
    "object matching the schema in the user message. No prose, no markdown, "
    "no code fences."
)


class ClaudeExtractor(ExtractorInterface):
    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        max_tokens: int = 1024,
        timeout: float = 60.0,
    ):
        self.api_key = api_key or settings.anthropic_api_key
        if not self.api_key:
            raise RuntimeError(
                "ClaudeExtractor requires ANTHROPIC_API_KEY (set in .env)."
            )
        self.model = model or settings.anthropic_model
        self.max_tokens = max_tokens
        self.timeout = timeout

    def _generate(self, prompt: str) -> str:
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": _API_VERSION,
            "content-type": "application/json",
        }
        payload = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "temperature": 0,
            "system": _SYSTEM,
            "messages": [{"role": "user", "content": prompt}],
        }
        resp = httpx.post(_API_URL, headers=headers, json=payload, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        # content is a list of blocks; take the text of the first text block.
        for block in data.get("content", []):
            if block.get("type") == "text":
                return block.get("text", "") or ""
        return ""
