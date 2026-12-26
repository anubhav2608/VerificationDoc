"""Provider-agnostic extractor interface.

Anything that can turn a document image into schema-valid fields qualifies.
Adding a provider (Gemini, a local model, ...) means one new file; the rules
engine, verdict logic and audit log do not change.
"""
from __future__ import annotations

from typing import Protocol

from models import CertificateExtraction, IDExtraction


class ExtractionError(Exception):
    """The model could not produce schema-valid output within the retry budget."""


class ExtractorUnavailable(RuntimeError):
    """The extractor cannot start at all (e.g. no API key). Not a per-document failure."""


class Extractor(Protocol):
    name: str            # recorded in the audit log, e.g. "claude:claude-sonnet-5-5"
    prompt_version: str  # recorded in the audit log

    def extract_id(self, image: bytes, media_type: str = "image/png") -> IDExtraction: ...

    def extract_certificate(self, image: bytes, media_type: str = "image/png") -> CertificateExtraction: ...
