"""ExtractorInterface (SPEC §6).

`extract(complaint_text)` is the public method the rest of the system uses.
`_generate(prompt)` is backend-specific; subclasses only implement that.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from backend.models import ExtractedComplaint


class ExtractorInterface(ABC):
    @abstractmethod
    def _generate(self, prompt: str) -> str:
        """Send a fully-built prompt to the backend, return raw text response."""
        raise NotImplementedError

    def extract(self, complaint_text: str) -> ExtractedComplaint:
        # Local import avoids a top-level cycle (extraction imports models).
        from backend.engine.extraction import extract_complaint

        return extract_complaint(complaint_text, extractor=self)
