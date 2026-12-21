"""Offline tests for the eval suite."""
from __future__ import annotations

from eval import metrics, run_eval
from extractors import ExtractionError


def test_noise_free_run_is_perfect_and_has_150_plus_cases():
    r = run_eval("label")
    m = r["metrics"]
    assert r["n"] >= 150
    assert m["false_approval_rate"] == 0 and m["acceptable_rate"] == 1 and m["field_accuracy"] == 1


def test_noisy_extraction_lowers_accuracy_but_never_approves_fraud():
    r = run_eval("noisy", per_scenario=12, p=0.2)
    m = r["metrics"]
    assert m["field_accuracy"] < 1
    assert m["false_approval_rate"] == 0, [x["case_id"] for x in r["rows"] if x["fraud"] and x["decision"] == "approve"]


def test_runs_are_reproducible():
    a = run_eval("noisy", per_scenario=4, p=0.2, seed=5)["rows"]
    b = run_eval("noisy", per_scenario=4, p=0.2, seed=5)["rows"]
    strip = lambda rows: [{k: v for k, v in r.items() if k != "latency_s"} for r in rows]
    assert strip(a) == strip(b)


def test_extraction_failures_count_as_review_and_are_reported():
    class Broken:
        name, prompt_version = "broken", "x"
        def extract_id(self, *a, **k): raise ExtractionError("boom")
        extract_certificate = extract_id
    r = run_eval("label", per_scenario=2, shared_extractor=Broken())
    m = r["metrics"]
    assert m["extraction_failure_rate"] == 1 and m["false_approval_rate"] == 0
    assert all(x["decision"] == "review" for x in r["rows"])


def test_metrics_math():
    rows = [dict(fraud=True, expected="reject", decision="approve", ok=False, scenario="a", latency_s=1, fields_right=1, fields_total=2, extraction_failed=False),
            dict(fraud=True, expected="reject", decision="reject", ok=True, scenario="a", latency_s=3, fields_right=2, fields_total=2, extraction_failed=False),
            dict(fraud=False, expected="approve", decision="review", ok=True, scenario="b", latency_s=2, fields_right=2, fields_total=2, extraction_failed=False)]
    m = metrics(rows)
    assert m["false_approval_rate"] == 0.5 and m["review_rate"] == 1 / 3
    assert m["genuine_review_rate"] == 1 and m["field_accuracy"] == 5 / 6


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t(); print("PASS ", t.__name__)
    print(f"{len(tests)}/{len(tests)} passed")
