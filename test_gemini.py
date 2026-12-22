"""Offline tests for the Gemini extractor (HTTP is faked)."""
from __future__ import annotations

import json

from extractors import ExtractionError, GeminiExtractor

GOOD = {"full_name": {"value": "A B", "confidence": 0.9}, "dob": {"value": "2000-01-02", "confidence": 0.9},
        "id_number": {"value": "123456789012", "confidence": 0.8}, "father_name": {"value": None, "confidence": 0}}


def reply(obj):
    return {"candidates": [{"content": {"parts": [{"text": obj if isinstance(obj, str) else json.dumps(obj)}]}}]}


def test_parses_valid_output():
    calls = []
    def post(url, key, body):
        calls.append((url, key, body)); return reply(GOOD)
    ex = GeminiExtractor(api_key="k", post=post).extract_id(b"img")
    assert ex.dob.value.isoformat() == "2000-01-02" and ex.id_number.confidence == 0.8
    url, key, body = calls[0]
    assert "gemini" in url and key == "k" and body["generationConfig"]["responseMimeType"] == "application/json"
    assert "inline_data" in body["contents"][0]["parts"][0]


def test_retries_once_then_succeeds():
    seq = iter([reply("not json"), reply(GOOD)])
    ex = GeminiExtractor(api_key="k", post=lambda *a: next(seq)).extract_id(b"img")
    assert ex.full_name.value == "A B"


def test_gives_up_after_retry_and_blocked_responses_raise():
    for r in (reply("{}"), {"promptFeedback": {"blockReason": "SAFETY"}}):
        try:
            GeminiExtractor(api_key="k", post=lambda *a, r=r: r).extract_id(b"img"); assert False
        except ExtractionError:
            pass


def test_missing_key_is_an_error_not_a_crash():
    import os
    os.environ.pop("GEMINI_API_KEY", None); os.environ.pop("GOOGLE_API_KEY", None)
    try:
        GeminiExtractor(); assert False
    except ExtractionError as e:
        assert "GEMINI_API_KEY" in str(e)


def test_failure_routes_to_review_through_the_pipeline():
    import random
    from generator import build_case, sample_people
    from models import Declaration
    from pipeline import run_case
    from registry import Registry
    reg = Registry(); reg.seed(n=50)
    c = build_case(sample_people(reg)[0], reg, random.Random(1), "genuine", "g")
    def boom(*a): raise ExtractionError("HTTP 429")
    v = run_case(Declaration.model_validate(c["label"]["declaration"]), c["id_png"], c["cert_png"],
                 GeminiExtractor(api_key="k", post=boom), reg)
    assert v.decision.value == "review"


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t(); print("PASS ", t.__name__)
    print(f"{len(tests)}/{len(tests)} passed")
