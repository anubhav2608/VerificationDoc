"""Wrap any extractor to space out calls and retry transient provider errors.

For free tiers: `min_interval` keeps requests under per-minute quotas, and HTTP 429 / 503
("busy", "quota") failures are retried after a pause before the case is given up to a human.
"""
from __future__ import annotations

import time

from extractors.base import ExtractionError

TRANSIENT = ("429", "503", "RESOURCE_EXHAUSTED", "UNAVAILABLE", "high demand", "quota")


class ThrottledExtractor:
    def __init__(self, inner, min_interval: float = 0.0, retries: int = 2, backoff: float = 20.0,
                 sleep=time.sleep, clock=time.monotonic):
        self.inner, self.min_interval, self.retries, self.backoff = inner, min_interval, retries, backoff
        self.name, self.prompt_version = inner.name, inner.prompt_version
        self._sleep, self._clock, self._last = sleep, clock, -1e9

    def _call(self, fn, *args):
        for attempt in range(self.retries + 1):
            wait = self.min_interval - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
            self._last = self._clock()
            try:
                return fn(*args)
            except ExtractionError as e:
                if attempt < self.retries and any(t in str(e) for t in TRANSIENT):
                    self._sleep(self.backoff * (attempt + 1))
                    continue
                raise

    def extract_id(self, image, media_type="image/png"):
        return self._call(self.inner.extract_id, image, media_type)

    def extract_certificate(self, image, media_type="image/png"):
        return self._call(self.inner.extract_certificate, image, media_type)

    def __getattr__(self, item):           # e.g. .usage on the wrapped Gemini extractor
        return getattr(self.inner, item)
