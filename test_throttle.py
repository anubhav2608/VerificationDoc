"""Offline tests for the call-pacing / retry wrapper."""
from __future__ import annotations

from extractors import ExtractionError
from extractors.throttle import ThrottledExtractor


class Flaky:
    name, prompt_version = "flaky", "v1"
    def __init__(self, errors): self.errors, self.calls = list(errors), 0
    def extract_id(self, image, media_type="image/png"):
        self.calls += 1
        if self.errors:
            raise ExtractionError(self.errors.pop(0))
        return "ok"
    extract_certificate = extract_id


def _wrap(inner, **kw):
    sleeps = []
    return ThrottledExtractor(inner, sleep=sleeps.append, **kw), sleeps


def test_retries_rate_limits_then_succeeds():
    w, sleeps = _wrap(Flaky(["Gemini API error: 429 RESOURCE_EXHAUSTED", "503 high demand"]), backoff=5)
    assert w.extract_id(b"x") == "ok" and w.inner.calls == 3 and sleeps == [5, 10]


def test_gives_up_after_retries_and_never_retries_real_errors():
    w, _ = _wrap(Flaky(["429"] * 5), retries=2, backoff=1)
    try:
        w.extract_id(b"x"); assert False
    except ExtractionError:
        assert w.inner.calls == 3
    w2, sleeps = _wrap(Flaky(["schema validation failed"]))
    try:
        w2.extract_id(b"x"); assert False
    except ExtractionError:
        assert w2.inner.calls == 1 and sleeps == []


def test_spaces_calls_and_keeps_name():
    t = [0.0]
    w = ThrottledExtractor(Flaky([]), min_interval=6, sleep=lambda s: t.__setitem__(0, t[0] + s), clock=lambda: t[0])
    w.extract_id(b"x"); w.extract_id(b"x")
    assert t[0] >= 6 and w.name == "flaky"


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t(); print("PASS ", t.__name__)
    print(f"{len(tests)}/{len(tests)} passed")
