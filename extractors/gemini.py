"""Gemini vision extractor (works on Google AI Studio's free tier; no card needed).

Same harness behaviours as the Claude extractor: output is re-validated with Pydantic,
one retry with the validation error fed back, then ExtractionError (-> human review).
Uses the plain REST API through urllib, so there is no extra dependency.

    GEMINI_API_KEY=...  (free key from https://aistudio.google.com/apikey)
    GEMINI_MODEL=...    (default gemini-3.5-flash-lite)

Free-tier quotas are small and change; `min_interval` spaces requests out to stay under them.
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
from typing import Callable, Optional, Type

from pydantic import BaseModel, ValidationError

from extractors.base import ExtractionError
from extractors.claude import CERT_PROMPT, ID_PROMPT, SYSTEM_PROMPT
from models import CertificateExtraction, IDExtraction

PROMPT_VERSION = "extract-v1-gemini"
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

_FIELD = '{"value": <value or null>, "confidence": <0 to 1>}'
SHAPES = {
    "IDExtraction": '{"full_name": F, "dob": F, "id_number": F, "father_name": F}',
    "CertificateExtraction": '{"full_name": F, "degree": F, "university": F, '
                             '"graduation_year": F, "certificate_no": F}',
}


def _http_post(url: str, key: str, body: dict, timeout: float = 90, rate_retries: int = 2) -> dict:
    """POST with a pause-and-retry on HTTP 429/503 (free-tier rate limits, busy model)."""
    req = urllib.request.Request(
        url, json.dumps(body).encode(),
        {"Content-Type": "application/json", "x-goog-api-key": key})
    for attempt in range(rate_retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and attempt < rate_retries:
                time.sleep(20 * (attempt + 1))
                continue
            raise ExtractionError(f"Gemini HTTP {e.code}: {e.read().decode(errors='replace')[:700]}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            raise ExtractionError(f"Gemini request failed: {e}") from None
    raise ExtractionError("Gemini rate limit: still HTTP 429 after retries")


class GeminiExtractor:
    def __init__(self, model: Optional[str] = None, api_key: Optional[str] = None,
                 post: Callable[[str, str, dict], dict] = _http_post,
                 max_retries: int = 1, min_interval: float = 0.0):
        self.model = model or os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
        self.key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not self.key and post is _http_post:
            raise ExtractionError("Set GEMINI_API_KEY (free key at https://aistudio.google.com/apikey)")
        self.post, self.max_retries, self.min_interval = post, max_retries, min_interval
        self.name = f"gemini:{self.model}"
        self.prompt_version = PROMPT_VERSION
        self._last = 0.0

    def extract_id(self, image: bytes, media_type: str = "image/png") -> IDExtraction:
        return self._extract(image, media_type, IDExtraction, ID_PROMPT)

    def extract_certificate(self, image: bytes, media_type: str = "image/png") -> CertificateExtraction:
        return self._extract(image, media_type, CertificateExtraction, CERT_PROMPT)

    def _extract(self, image: bytes, media_type: str, schema: Type[BaseModel], prompt: str):
        shape = SHAPES[schema.__name__]
        text = (f"{prompt}\nRespond with ONLY a JSON object of this shape, where each F is "
                f"{_FIELD}:\n{shape}")
        contents = [{"role": "user", "parts": [
            {"inline_data": {"mime_type": media_type, "data": base64.b64encode(image).decode()}},
            {"text": text}]}]
        last: Optional[Exception] = None
        for _ in range(self.max_retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            resp = self.post(ENDPOINT.format(model=self.model), self.key or "", {
                "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT.replace(
                    "7. Always respond by calling the provided tool.",
                    "7. Respond only with the requested JSON.")}]},
                "contents": contents,
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0}})
            try:
                raw = resp["candidates"][0]["content"]["parts"][0]["text"]
            except (KeyError, IndexError, TypeError):
                reason = (resp.get("promptFeedback") or {}).get("blockReason") if isinstance(resp, dict) else None
                raise ExtractionError(f"Gemini returned no content (blockReason={reason})") from None
            try:
                return schema.model_validate(json.loads(raw))
            except (ValidationError, json.JSONDecodeError) as e:
                last = e
                contents += [{"role": "model", "parts": [{"text": raw}]},
                             {"role": "user", "parts": [{"text":
                              f"That output was invalid:\n{e}\nReturn corrected JSON only."}]}]
        raise ExtractionError(f"no valid output after {self.max_retries + 1} attempt(s): {last}")
