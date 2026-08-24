"""Backend factory. `get_extractor()` returns the configured implementation."""
from __future__ import annotations

from backend.config import settings
from backend.llm.base import ExtractorInterface


def get_extractor() -> ExtractorInterface:
    if settings.llm_backend == "ollama":
        from backend.llm.ollama_extractor import OllamaExtractor

        return OllamaExtractor()
    if settings.llm_backend == "claude":
        from backend.llm.claude_extractor import ClaudeExtractor

        return ClaudeExtractor()
    raise RuntimeError(
        f"Unknown LLM_BACKEND={settings.llm_backend!r}. Use 'ollama' or 'claude'."
    )
