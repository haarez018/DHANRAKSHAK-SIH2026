"""Ollama backend for extraction.

Uses the /api/generate endpoint with format="json" so the model is constrained
to emit a JSON object. Temperature 0 for determinism.
"""
from __future__ import annotations

import httpx

from backend.config import settings
from backend.llm.base import ExtractorInterface


class OllamaExtractor(ExtractorInterface):
    def __init__(self, url: str | None = None, model: str | None = None, timeout: float = 120.0):
        self.url = (url or settings.ollama_url).rstrip("/")
        self.model = model or settings.ollama_model
        self.timeout = timeout

    def _generate(self, prompt: str) -> str:
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0},
        }
        resp = httpx.post(f"{self.url}/api/generate", json=payload, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json().get("response", "") or ""
