"""End-to-end run: documents -> extractor -> rules -> verdict -> review queue + audit log.

    python run_flow.py                               # simulated reader, no key needed
    python run_flow.py --extractor noisy --p 0.2     # simulated misreads
    python run_flow.py --extractor gemini --n 6      # free Gemini (GEMINI_API_KEY)
    python run_flow.py --extractor claude --n 6      # Claude (ANTHROPIC_API_KEY + credit)
Then:  python review_app.py   and open http://127.0.0.1:8000
"""
from __future__ import annotations

import argparse
import random
import sys

from extractors import ExtractionError, LabelExtractor
from extractors.noisy import NoisyExtractor
from generator import SCENARIOS, build_case, sample_people
from models import Declaration
from pipeline import run_case
from registry import Registry
from store import Store


def build_extractor(kind: str, sleep: float):
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    if kind == "gemini":
        from extractors import GeminiExtractor
        return GeminiExtractor(min_interval=sleep)
    if kind == "claude":
        import os
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise ExtractionError("Set ANTHROPIC_API_KEY first (environment variable or .env file).")
        from extractors import ClaudeExtractor
        return ClaudeExtractor()
    return None


def run_flow(store: Store, kind: str = "label", n: int = 9, p: float = 0.15, sleep: float = 0.0,
             seed: int = 21, extractor=None, log=print) -> list[tuple]:
    extractor = extractor or build_extractor(kind, sleep)
    reg = Registry()
    reg.seed(n=50)
    people, rng = sample_people(reg), random.Random(seed)
    scenarios = list(SCENARIOS)
    results = []
    for i in range(n):
        scenario = scenarios[i % len(scenarios)]
        case_id = f"flow-{seed}-{i:02d}-{scenario}"
        c = build_case(rng.choice(people), reg, rng, scenario, case_id)
        decl = Declaration.model_validate(c["label"]["declaration"])
        ex = extractor or (NoisyExtractor.from_label(c["label"], p_error=p, seed=seed + i)
                           if kind == "noisy" else LabelExtractor.from_label(c["label"]))
        v = run_case(decl, c["id_png"], c["cert_png"], ex, reg, store=store)
        status = store.get(case_id)["status"]
        ok = "ok " if v.decision.value in c["label"]["acceptable"] else "BAD"
        log(f"{ok} {scenario:17} -> {v.decision.value:7} ({status}) {v.reasons[0][:70]}")
        results.append((scenario, v.decision.value, status, ok.strip()))
    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--extractor", choices=["label", "noisy", "gemini", "claude"], default="label")
    ap.add_argument("--n", type=int, default=9, help="number of cases (cycles through the 9 scenarios)")
    ap.add_argument("--p", type=float, default=0.15)
    ap.add_argument("--sleep", type=float, default=0.0, help="seconds between model calls")
    ap.add_argument("--seed", type=int, default=21)
    ap.add_argument("--db", default="audit.db")
    a = ap.parse_args()
    try:
        store = Store(a.db)
        res = run_flow(store, a.extractor, a.n, a.p, a.sleep, a.seed)
    except ExtractionError as e:
        print(e)
        return 1
    c = store.counts()
    print(f"\n{len(res)} cases processed. approved/rejected automatically: {c['closed']}, "
          f"waiting for a person: {c['pending']}. audit chain intact: {store.verify_chain()}")
    print("Next: python review_app.py   ->  http://127.0.0.1:8000")
    return 0


if __name__ == "__main__":
    sys.exit(main())
