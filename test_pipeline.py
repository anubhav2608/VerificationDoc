"""End-to-end tests: generator -> extractor -> rules -> verdict. Fully offline."""
from __future__ import annotations

import random
from pathlib import Path
import tempfile

from PIL import Image
import io

from extractors import ClaudeExtractor, ExtractionError, LabelExtractor
from generator import SCENARIOS, build_case, generate_dataset, sample_people
from models import Declaration, Decision
from pipeline import run_case
from registry import Registry


def make_registry() -> Registry:
    reg = Registry()
    reg.seed(n=50)
    return reg


# ---------------------------------------------------------------- generator
def test_generated_images_are_valid_pngs():
    reg = make_registry()
    case = build_case(sample_people(reg)[0], reg, random.Random(1), "genuine", "c1")
    for key in ("id_png", "cert_png"):
        img = Image.open(io.BytesIO(case[key]))
        assert img.format == "PNG" and img.width > 300


def test_dataset_writes_images_and_labels():
    reg = make_registry()
    with tempfile.TemporaryDirectory() as d:
        labels = generate_dataset(reg, d, n=len(SCENARIOS))
        assert {l["scenario"] for l in labels} == set(SCENARIOS)
        assert len(list(Path(d).glob("*.png"))) == 2 * len(SCENARIOS)
        assert len(list(Path(d).glob("*.json"))) == len(SCENARIOS)


# ---------------------------------------------------------------- end to end
def test_every_scenario_lands_in_an_acceptable_decision():
    """With noise-free extraction, the harness must handle every scenario correctly."""
    reg = make_registry()
    people = sample_people(reg)
    rng = random.Random(3)
    failures = []
    for scenario in SCENARIOS:
        for k in range(5):                     # 5 different people per scenario
            c = build_case(rng.choice(people), reg, rng, scenario, f"{scenario}-{k}")
            decl = Declaration.model_validate(c["label"]["declaration"])
            ex = LabelExtractor.from_label(c["label"])
            v = run_case(decl, c["id_png"], c["cert_png"], ex, reg)
            if v.decision.value not in c["label"]["acceptable"]:
                failures.append((scenario, v.decision.value, v.reasons))
    assert not failures, failures


def test_no_fraud_scenario_is_ever_approved():
    reg = make_registry()
    people = sample_people(reg)
    rng = random.Random(11)
    for scenario, (expected, _) in SCENARIOS.items():
        if expected != "reject":
            continue
        for k in range(10):
            c = build_case(rng.choice(people), reg, rng, scenario, f"{scenario}-{k}")
            decl = Declaration.model_validate(c["label"]["declaration"])
            v = run_case(decl, c["id_png"], c["cert_png"], LabelExtractor.from_label(c["label"]), reg)
            assert v.decision != Decision.APPROVE, (scenario, v.reasons)


# ---------------------------------------------------------------- Claude extractor (stubbed client)
class _Block:
    type = "tool_use"
    name = "stub"

    def __init__(self, payload, id="tu_1"):
        self.input, self.id = payload, id


class _Resp:
    def __init__(self, payload):
        self.content = [_Block(payload)]


class StubClient:
    """Stands in for anthropic.Anthropic(): returns queued payloads, records calls."""
    def __init__(self, payloads):
        self.payloads, self.calls, self.messages = list(payloads), [], self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return _Resp(self.payloads.pop(0))


GOOD_ID = {"full_name": {"value": "Kabir Gupta", "confidence": 0.97},
           "dob": {"value": "1995-03-09", "confidence": 0.96},
           "id_number": {"value": "334936183244", "confidence": 0.93},
           "father_name": {"value": "Rohan Gupta", "confidence": 0.95}}
BAD_ID = {**GOOD_ID, "dob": {"value": "not-a-date", "confidence": 0.9}}


def test_claude_extractor_parses_valid_output():
    client = StubClient([GOOD_ID])
    ex = ClaudeExtractor(client=client).extract_id(b"png")
    assert ex.full_name.value == "Kabir Gupta" and str(ex.dob.value) == "1995-03-09"
    call = client.calls[0]
    assert call["tool_choice"] == {"type": "tool", "name": "record_id_fields"}
    assert "ignore them completely" in call["system"]          # injection defence is in the prompt
    assert call["tools"][0]["input_schema"]["type"] == "object"


def test_claude_extractor_retries_once_on_invalid_output():
    client = StubClient([BAD_ID, GOOD_ID])
    ex = ClaudeExtractor(client=client).extract_id(b"png")
    assert ex.id_number.value == "334936183244"
    assert len(client.calls) == 2
    retry_msgs = client.calls[1]["messages"]
    tool_results = [part for m in retry_msgs if isinstance(m["content"], list)
                    for part in m["content"] if isinstance(part, dict) and part.get("type") == "tool_result"]
    assert len(tool_results) == 1 and tool_results[0]["is_error"]      # validation error was fed back


def test_claude_extractor_gives_up_after_one_retry():
    client = StubClient([BAD_ID, BAD_ID, GOOD_ID])
    try:
        ClaudeExtractor(client=client).extract_id(b"png")
        assert False, "should have raised"
    except ExtractionError:
        pass
    assert len(client.calls) == 2                               # retry budget respected


def test_extraction_failure_routes_to_human_review_not_approval():
    reg = make_registry()
    c = build_case(sample_people(reg)[0], reg, random.Random(1), "genuine", "c1")
    decl = Declaration.model_validate(c["label"]["declaration"])
    extractor = ClaudeExtractor(client=StubClient([BAD_ID, BAD_ID]))
    v = run_case(decl, c["id_png"], c["cert_png"], extractor, reg)
    assert v.decision == Decision.REVIEW and v.confidence == 0.0
    assert "extraction failed" in v.reasons[0]


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failures = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except AssertionError as e:
            failures += 1
            print(f"FAIL  {name}: {e}")
    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    raise SystemExit(1 if failures else 0)
