"""Deterministic, configurable rules engine.

The LLM only *extracts*. Every judgement about whether a document can be trusted is
made here, by plain code that can be unit-tested and audited. WHICH checks run, their
severity and their thresholds come from `rules.yaml` (see ruleconfig.py); HOW each
kind of check works is fixed code below.

Pipeline:  run_checks(...)  ->  list[CheckResult]
           decide(...)      ->  Verdict (approve / reject / review), stamped with the config version

Routing logic worth knowing:
  * hard failure                      -> REJECT
  * soft failure                      -> REVIEW
  * a failure that rests on a field the model read with low confidence
    -> REVIEW instead of REJECT (it may be an extraction error, not fraud)
  * everything passes but some field was read with low confidence -> REVIEW
"""
from __future__ import annotations

import re
from datetime import date
from difflib import SequenceMatcher
from typing import Optional

from models import (
    CertificateExtraction, CheckResult, Declaration, Decision,
    IDExtraction, Verdict,
)
from registry import Registry, verhoeff_valid
from ruleconfig import RuleSet, RuleSpec, Thresholds, default_ruleset


# ---------------------------------------------------------------- helpers
def normalize_name(name: str) -> str:
    name = re.sub(r"[^a-z\s]", " ", name.lower())
    return " ".join(sorted(name.split()))     # token-sorted: "Sharma Aarav" == "Aarav Sharma"


def name_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, normalize_name(a), normalize_name(b)).ratio()


def _same_text(a, b) -> bool:
    return normalize_name(str(a)) == normalize_name(str(b))


def _empty(v) -> bool:
    return v is None or v == ""


def _label(field: str) -> str:
    doc, name = field.split(".", 1)
    return f"{'ID' if doc == 'id' else 'certificate'} {name.replace('_', ' ')}"


def _get(id_ex, cert_ex, field: str):
    doc, name = field.split(".", 1)
    ex = id_ex if doc == "id" else cert_ex
    return None if ex is None else getattr(ex, name).value


def _compare(kind: str, a, b, threshold: float) -> tuple[bool, str]:
    """Return (match, extra detail for the failure message)."""
    if kind == "exact":
        return a == b, ""
    if kind == "int":
        return int(a) == int(b), ""
    if kind == "text":
        return _same_text(a, b), ""
    sim = name_similarity(str(a), str(b))
    return sim >= threshold, f" (similarity {sim:.2f})"


# ---------------------------------------------------------------- one rule
def _eval(spec: RuleSpec, decl: Declaration, id_ex, cert_ex, registry: Registry,
          th: Thresholds, today: date) -> Optional[CheckResult]:
    """Run one rule. Returns None when the rule does not apply (a field it needs is absent)."""
    t = spec.type

    def res(passed: bool, detail: str, fields: list[str]) -> CheckResult:
        return CheckResult(rule_id=spec.id, passed=passed, severity=spec.severity,
                           detail="" if passed else detail, fields=fields)

    def lookup(key):
        return registry.lookup_identity(key) if spec.registry == "identity" else registry.lookup_degree(key)

    if t == "required_fields":
        ok = all(not _empty(_get(id_ex, cert_ex, f)) for f in spec.fields)
        what = "ID" if spec.fields[0].startswith("id.") else "certificate"
        return res(ok, f"{what} is missing a required field", spec.fields)

    if t == "pattern":
        v = _get(id_ex, cert_ex, spec.field)
        if _empty(v):
            return None
        return res(bool(re.fullmatch(spec.pattern, str(v))),
                   f"{_label(spec.field)} '{v}' does not match the expected format", [spec.field])

    if t == "checksum":
        v = _get(id_ex, cert_ex, spec.field)
        if _empty(v) or (spec.only_if_pattern and not re.fullmatch(spec.only_if_pattern, str(v))):
            return None
        return res(verhoeff_valid(str(v)), f"{_label(spec.field)} fails its checksum", [spec.field])

    if t == "matches_declared":
        ext, dec = _get(id_ex, cert_ex, spec.field), getattr(decl, spec.declared)
        if _empty(ext) or _empty(dec):
            return None
        ok, extra = _compare(spec.compare, ext, dec, spec.threshold or th.name_match)
        return res(ok, f"{_label(spec.field)} '{ext}' vs declared '{dec}'{extra}", [spec.field])

    if t == "age_in_range":
        dob = _get(id_ex, cert_ex, spec.field)
        if _empty(dob):
            return None
        age = (today - dob).days // 365
        ok = dob <= today and th.min_age <= age <= th.max_age
        return res(ok, f"DOB {dob} implies age {age}", [spec.field])

    if t == "graduation_plausible":
        year = _get(id_ex, cert_ex, spec.year_field)
        if _empty(year):
            return None
        ok = year <= today.year and year - decl.dob.year >= th.min_grad_age
        return res(ok, f"graduation year {year} is implausible for DOB {decl.dob}", [spec.year_field])

    if t == "number_encodes_year":
        num, year = _get(id_ex, cert_ex, spec.number_field), _get(id_ex, cert_ex, spec.year_field)
        if _empty(num) or _empty(year):
            return None
        m = re.fullmatch(spec.pattern, str(num))
        if not m:
            return None
        return res(int(m.group(1)) == int(year),
                   f"certificate number encodes {m.group(1)}, certificate says {year}",
                   [spec.number_field, spec.year_field])

    if t == "registry_exists":
        key = _get(id_ex, cert_ex, spec.key_field)
        if _empty(key) or (spec.key_pattern and not re.fullmatch(spec.key_pattern, str(key))):
            return None
        return res(lookup(key) is not None,
                   f"{_label(spec.key_field)} {key} not found in registry", [spec.key_field])

    if t == "registry_status":
        key = _get(id_ex, cert_ex, spec.key_field)
        rec = None if _empty(key) else lookup(key)
        if rec is None:
            return None                       # registry_exists reports the miss
        return res(rec.status == spec.ok_status, f"registry status is '{rec.status}'", [spec.key_field])

    if t == "registry_matches":
        key, ext = _get(id_ex, cert_ex, spec.key_field), _get(id_ex, cert_ex, spec.field)
        rec = None if _empty(key) else lookup(key)
        if rec is None or _empty(ext):
            return None
        theirs = getattr(rec, spec.record_field)
        ok, extra = _compare(spec.compare, ext, theirs, spec.threshold or th.name_match)
        return res(ok, f"{_label(spec.field)} '{ext}' vs registry '{theirs}'{extra}", [spec.field])

    if t == "cross_doc_match":
        a, b = _get(id_ex, cert_ex, spec.field), _get(id_ex, cert_ex, spec.other_field)
        if _empty(a) or _empty(b):
            return None
        ok, extra = _compare("name", a, b, spec.threshold or th.name_match)
        return res(ok, f"{_label(spec.field)} '{a}' vs {_label(spec.other_field)} '{b}'{extra}",
                   [spec.field, spec.other_field])

    raise AssertionError(f"unhandled rule type {t}")      # unreachable: types are validated on load


# ---------------------------------------------------------------- checks
def run_checks(
    decl: Declaration,
    id_ex: Optional[IDExtraction],
    cert_ex: Optional[CertificateExtraction],
    registry: Registry,
    cfg: Optional[RuleSet] = None,
    today: Optional[date] = None,
) -> list[CheckResult]:
    cfg = cfg or default_ruleset()
    today = today or date.today()
    present = {"id": id_ex is not None, "cert": cert_ex is not None}
    out: list[CheckResult] = []
    for spec in cfg.active:
        if not all(present[d] for d in spec.docs()):
            continue                           # the document this rule reads was not submitted
        r = _eval(spec, decl, id_ex, cert_ex, registry, cfg.thresholds, today)
        if r is not None:
            out.append(r)
    return out


# ---------------------------------------------------------------- verdict
def _field_confidences(id_ex, cert_ex) -> dict[str, float]:
    conf: dict[str, float] = {}
    if id_ex is not None:
        for k in ("full_name", "dob", "id_number", "father_name"):
            f = getattr(id_ex, k)
            if f.value is not None:
                conf[f"id.{k}"] = f.confidence
    if cert_ex is not None:
        for k in ("full_name", "degree", "university", "graduation_year", "certificate_no"):
            f = getattr(cert_ex, k)
            if f.value is not None:
                conf[f"cert.{k}"] = f.confidence
    return conf


def decide(
    case_id: str,
    checks: list[CheckResult],
    id_ex: Optional[IDExtraction],
    cert_ex: Optional[CertificateExtraction],
    cfg: Optional[RuleSet] = None,
) -> Verdict:
    cfg = cfg or default_ruleset()
    conf = _field_confidences(id_ex, cert_ex)
    shaky = {k for k, c in conf.items() if c < cfg.thresholds.min_field_conf}
    failed = [c for c in checks if not c.passed]

    hard_confident, hard_shaky, soft = [], [], []
    for c in failed:
        if c.severity == "soft":
            soft.append(c)
        elif any(f in shaky for f in c.fields):
            hard_shaky.append(c)          # might be a misread, not fraud
        else:
            hard_confident.append(c)

    if hard_confident:
        decision = Decision.REJECT
        involved = [conf[f] for c in hard_confident for f in c.fields if f in conf]
        confidence = round(sum(involved) / len(involved), 2) if involved else 0.9
        reasons = [c.detail for c in hard_confident]
    elif hard_shaky or soft:
        decision = Decision.REVIEW
        confidence = 0.5
        reasons = [f"{c.detail} (field read with low confidence; may be an extraction error)"
                   for c in hard_shaky] + [c.detail for c in soft]
    elif shaky:
        decision = Decision.REVIEW
        confidence = 0.5
        reasons = [f"all checks passed but low-confidence extraction on: {', '.join(sorted(shaky))}"]
    else:
        decision = Decision.APPROVE
        confidence = round(min(conf.values()), 2) if conf else 0.0
        reasons = ["all checks passed"]

    return Verdict(case_id=case_id, decision=decision, confidence=confidence, reasons=reasons,
                   checks=checks, config_version=cfg.config_version)


def verify(
    decl: Declaration,
    id_ex: Optional[IDExtraction],
    cert_ex: Optional[CertificateExtraction],
    registry: Registry,
    cfg: Optional[RuleSet] = None,
    today: Optional[date] = None,
) -> Verdict:
    cfg = cfg or default_ruleset()
    checks = run_checks(decl, id_ex, cert_ex, registry, cfg, today)
    return decide(decl.case_id, checks, id_ex, cert_ex, cfg)
