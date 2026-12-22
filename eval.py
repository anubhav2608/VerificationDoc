"""Evaluation suite: run an extractor over a labelled synthetic dataset and report metrics.

    python eval.py --extractor label            # noise-free: checks the harness itself
    python eval.py --extractor noisy --p 0.15   # simulated misreads: checks robustness
    python eval.py --extractor claude           # live; needs ANTHROPIC_API_KEY and credit
    python eval.py --extractor gemini --per-scenario 2 --sleep 6   # free tier; needs GEMINI_API_KEY

Headline metrics
  false-approval rate : fraud cases the harness approved (the number that must be 0)
  false-reject rate   : genuine cases it rejected outright
  review rate         : cases routed to a human (overall and on genuine cases)
  field accuracy      : extracted fields equal to the ground truth the document shows
Writes a JSON report (--out) with per-case rows so runs can be compared.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time

from extractors import ExtractionError, LabelExtractor
from extractors.noisy import NoisyExtractor
from generator import SCENARIOS, build_case, sample_people
from models import Declaration
from pipeline import run_case
from registry import Registry

ID_FIELDS = ("full_name", "dob", "id_number", "father_name")
CERT_FIELDS = ("full_name", "degree", "university", "graduation_year", "certificate_no")


def _pct(a: int, b: int) -> float:
    return a / b if b else 0.0


class Recorder:
    """Wraps an extractor and keeps what it returned, so scoring never costs a second model call."""

    def __init__(self, inner):
        self.inner, self.name, self.prompt_version = inner, inner.name, inner.prompt_version
        self.id = self.cert = None

    def extract_id(self, image, media_type="image/png"):
        self.id = self.inner.extract_id(image, media_type)
        return self.id

    def extract_certificate(self, image, media_type="image/png"):
        self.cert = self.inner.extract_certificate(image, media_type)
        return self.cert


def make_extractor(kind: str, label: dict, p: float, seed: int):
    if kind == "label":
        return LabelExtractor.from_label(label)
    if kind == "noisy":
        return NoisyExtractor.from_label(label, p_error=p, seed=seed)
    raise ValueError(kind)


def run_eval(kind: str = "label", per_scenario: int = 17, seed: int = 11, p: float = 0.1,
             shared_extractor=None) -> dict:
    """shared_extractor: a real extractor (e.g. ClaudeExtractor); used instead of `kind`."""
    reg = Registry()
    reg.seed(n=50)
    people, rng = sample_people(reg), random.Random(seed)
    rows = []
    for scenario, (expected, acceptable) in SCENARIOS.items():
        for k in range(per_scenario):
            case_id = f"{scenario}-{k}"
            c = build_case(rng.choice(people), reg, rng, scenario, case_id)
            label = c["label"]
            decl = Declaration.model_validate(label["declaration"])
            ex = Recorder(shared_extractor or make_extractor(kind, label, p, seed * 1000 + len(rows)))
            t0 = time.perf_counter()
            v = run_case(decl, c["id_png"], c["cert_png"], ex, reg)
            latency = time.perf_counter() - t0
            row = {"case_id": case_id, "scenario": scenario, "expected": expected,
                   "acceptable": acceptable, "decision": v.decision.value,
                   "ok": v.decision.value in acceptable, "fraud": "approve" not in acceptable,
                   "extraction_failed": v.reasons[:1] and v.reasons[0].startswith("extraction failed"),
                   "latency_s": round(latency, 4), "fields_right": 0, "fields_total": 0, "misses": [], "miss_detail": [], "reason": ""}
            if row["extraction_failed"]:
                row["reason"] = v.reasons[0][:300]
            for fields, got, shown in ((ID_FIELDS, ex.id, label["id_shown"]),
                                       (CERT_FIELDS, ex.cert, label["cert_shown"])):
                if got is None:        # extraction failed before this document was read
                    continue
                for f in fields:
                    row["fields_total"] += 1
                    if str(getattr(got, f).value) == str(shown.get(f)):
                        row["fields_right"] += 1
                    else:
                        row["misses"].append(f)
                        row["miss_detail"].append(
                            f"{row['case_id']} {f}: read {getattr(got, f).value!r} "
                            f"(conf {getattr(got, f).confidence:.2f}), document shows {shown.get(f)!r}")
            rows.append(row)
    return {"extractor": getattr(shared_extractor, "name", kind), "n": len(rows),
            "metrics": metrics(rows), "rows": rows}


def metrics(rows: list[dict]) -> dict:
    fraud = [r for r in rows if r["fraud"]]
    genuine = [r for r in rows if r["expected"] == "approve"]
    lat = sorted(r["latency_s"] for r in rows)
    fr, ft = sum(r["fields_right"] for r in rows), sum(r["fields_total"] for r in rows)
    per_scn = {}
    for r in rows:
        d = per_scn.setdefault(r["scenario"], {"n": 0, "ok": 0, "decisions": {}})
        d["n"] += 1; d["ok"] += r["ok"]
        d["decisions"][r["decision"]] = d["decisions"].get(r["decision"], 0) + 1
    return {
        "false_approval_rate": _pct(sum(r["decision"] == "approve" for r in fraud), len(fraud)),
        "false_approvals": sum(r["decision"] == "approve" for r in fraud),
        "fraud_cases": len(fraud),
        "false_reject_rate": _pct(sum(r["decision"] == "reject" for r in genuine), len(genuine)),
        "review_rate": _pct(sum(r["decision"] == "review" for r in rows), len(rows)),
        "genuine_review_rate": _pct(sum(r["decision"] == "review" for r in genuine), len(genuine)),
        "acceptable_rate": _pct(sum(r["ok"] for r in rows), len(rows)),
        "extraction_failure_rate": _pct(sum(bool(r["extraction_failed"]) for r in rows), len(rows)),
        "field_accuracy": _pct(fr, ft),
        "latency_p50_s": statistics.median(lat) if lat else 0.0,
        "latency_p95_s": lat[int(0.95 * (len(lat) - 1))] if lat else 0.0,
        "per_scenario": per_scn,
    }


def print_report(rep: dict) -> None:
    m = rep["metrics"]
    print(f"extractor: {rep['extractor']}   cases: {rep['n']}\n")
    print(f"{'scenario':18} {'n':>3} {'acceptable':>11}   decisions")
    for s, d in m["per_scenario"].items():
        print(f"{s:18} {d['n']:>3} {d['ok']:>7}/{d['n']:<3}   {d['decisions']}")
    print(f"""
false-approval rate : {m['false_approval_rate']:.1%}  ({m['false_approvals']}/{m['fraud_cases']} fraud cases)   <- must be 0
false-reject rate   : {m['false_reject_rate']:.1%}  (genuine cases rejected)
review rate         : {m['review_rate']:.1%}  (genuine cases: {m['genuine_review_rate']:.1%})
acceptable decisions: {m['acceptable_rate']:.1%}
extraction failures : {m['extraction_failure_rate']:.1%}
field accuracy      : {m['field_accuracy']:.1%}
latency p50 / p95   : {m['latency_p50_s']:.2f}s / {m['latency_p95_s']:.2f}s""")
    by_field, detail = {}, []
    for r in rep["rows"]:
        for f in r["misses"]:
            by_field[f] = by_field.get(f, 0) + 1
        detail += r["miss_detail"]
    if by_field:
        print("\nmisread fields: " + ", ".join(f"{f} x{n}" for f, n in sorted(by_field.items(), key=lambda x: -x[1])))
        for d in detail[:12]:
            print("  " + d)
    why = {}
    for r in rep["rows"]:
        if r.get("reason"):
            why[r["reason"]] = why.get(r["reason"], 0) + 1
    for reason, n in sorted(why.items(), key=lambda x: -x[1])[:3]:
        print(f"\nextraction failed x{n}: {reason}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--extractor", choices=["label", "noisy", "claude", "gemini"], default="label")
    ap.add_argument("--per-scenario", type=int, default=17, help="17 x 9 scenarios = 153 cases")
    ap.add_argument("--p", type=float, default=0.1, help="misread probability for --extractor noisy")
    ap.add_argument("--sleep", type=float, default=0.0, help="seconds between model calls (free-tier rate limits)")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--out", default="eval_report.json")
    a = ap.parse_args()
    shared = None
    if a.extractor == "gemini":
        try:
            from dotenv import load_dotenv
            load_dotenv()
        except ImportError:
            pass
        from extractors import GeminiExtractor
        try:
            shared = GeminiExtractor(min_interval=a.sleep)
        except ExtractionError as ex:
            print(ex)
            return 1
    if a.extractor == "claude":
        try:
            from dotenv import load_dotenv
            load_dotenv()
        except ImportError:
            pass
        import os
        if not os.environ.get("ANTHROPIC_API_KEY"):
            print("Set ANTHROPIC_API_KEY first (environment variable or .env file).")
            return 1
        from extractors import ClaudeExtractor
        shared = ClaudeExtractor()
    rep = run_eval(a.extractor, a.per_scenario, a.seed, a.p, shared)
    print_report(rep)
    with open(a.out, "w") as f:
        json.dump(rep, f, indent=1, default=str)
    print(f"\nreport written to {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
