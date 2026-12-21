"""Live smoke test: run the real Claude extractor on one case per scenario.

    export ANTHROPIC_API_KEY=...     # or put ANTHROPIC_API_KEY=... in a .env file
    python smoke_claude.py

Prints field-level extraction accuracy against the generator's ground truth and the
final verdict for each case. Costs a few cents. The offline test suites do not need a key.
"""
from __future__ import annotations

import os
import random
import sys

try:  # optional: load ANTHROPIC_API_KEY from a local .env file (git-ignored)
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

from extractors import ClaudeExtractor, ExtractionError
from generator import SCENARIOS, build_case, sample_people
from models import Declaration
from pipeline import run_case
from registry import Registry

ID_FIELDS = ("full_name", "dob", "id_number", "father_name")
CERT_FIELDS = ("full_name", "degree", "university", "graduation_year", "certificate_no")


def main() -> int:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("Set ANTHROPIC_API_KEY first (environment variable or .env file).")
        return 1
    reg = Registry()
    reg.seed(n=50)
    people = sample_people(reg)
    rng = random.Random(5)
    extractor = ClaudeExtractor()
    print(f"extractor: {extractor.name}  prompt: {extractor.prompt_version}\n")

    right = total = 0
    for scenario, (expected, acceptable) in SCENARIOS.items():
        c = build_case(rng.choice(people), reg, rng, scenario, f"smoke-{scenario}")
        label = c["label"]
        decl = Declaration.model_validate(label["declaration"])
        try:
            id_ex = extractor.extract_id(c["id_png"])
            cert_ex = extractor.extract_certificate(c["cert_png"])
        except ExtractionError as e:
            print(f"{scenario:18} EXTRACTION FAILED: {e}")
            continue
        misses = []
        for fields, ex, shown, tag in ((ID_FIELDS, id_ex, label["id_shown"], "id"),
                                       (CERT_FIELDS, cert_ex, label["cert_shown"], "cert")):
            for f in fields:
                total += 1
                got, want = getattr(ex, f).value, shown.get(f)
                if str(got) == str(want):
                    right += 1
                else:
                    misses.append(f"{tag}.{f}: got {got!r}, want {want!r}")
        verdict = run_case(decl, c["id_png"], c["cert_png"], extractor, reg)
        ok = "ok " if verdict.decision.value in acceptable else "BAD"
        print(f"{scenario:18} {ok} decision={verdict.decision.value:7} (expected {expected})"
              f"  extraction misses: {len(misses)}")
        for m in misses:
            print(f"    - {m}")
    print(f"\nfield accuracy: {right}/{total} = {right / total:.1%}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
