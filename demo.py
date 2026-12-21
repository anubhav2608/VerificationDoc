"""Fill a Store with synthetic cases (all scenarios) so the review UI has something to show."""
from __future__ import annotations

import random

from extractors import LabelExtractor
from generator import SCENARIOS, build_case, sample_people
from models import Declaration
from pipeline import run_case
from registry import Registry
from store import Store


def seed_demo(store: Store, per_scenario: int = 2) -> int:
    reg = Registry()
    reg.seed(n=50)
    people, rng, n = sample_people(reg), random.Random(7), 0
    for sc in SCENARIOS:
        for k in range(per_scenario):
            c = build_case(rng.choice(people), reg, rng, sc, f"{sc}-{k}")
            decl = Declaration.model_validate(c["label"]["declaration"])
            run_case(decl, c["id_png"], c["cert_png"], LabelExtractor.from_label(c["label"]), reg, store=store)
            n += 1
    return n
