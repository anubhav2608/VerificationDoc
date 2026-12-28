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


_SECRET = None


def redact(text: str) -> str:
    """Scrub anything that looks like an API key (and the configured keys) from text that may be shown or logged."""
    import os
    import re
    t = str(text)
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY"):
        v = os.environ.get(var)
        if v and len(v) >= 8:
            t = t.replace(v, "[redacted]")
    return re.sub(r"(sk-ant-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z_\-]{20,}|(?i:key=)[^&\s'\"]{8,})", "[redacted]", t)
