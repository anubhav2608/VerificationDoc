"""Deterministic rules engine.

The LLM only *extracts*. Every judgement about whether a document can be
trusted is made here, by plain code that can be unit-tested and audited.

Pipeline:  run_checks(...)  ->  list[CheckResult]
           decide(...)      ->  Verdict (approve / reject / review)

Routing logic worth knowing:
  * hard failure                      -> REJECT
  * soft failure                      -> REVIEW
  * a failure that rests on a field the model read with low confidence
    -> REVIEW instead of REJECT (it may be an extraction error, not fraud)
  * everything passes but some field was read with low confidence -> REVIEW
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher
from typing import Optional

from models import (
    CertificateExtraction, CheckResult, Declaration, Decision,
    IDExtraction, Verdict,
)
from registry import Registry, verhoeff_valid


@dataclass
class Config:
    min_field_conf: float = 0.85      # below this, a field is "shaky"
    name_match_threshold: float = 0.85
    min_age: int = 18
    max_age: int = 100
    min_grad_age: int = 17            # earliest plausible graduation age


# ---------------------------------------------------------------- helpers
def normalize_name(name: str) -> str:
    name = re.sub(r"[^a-z\s]", " ", name.lower())
    return " ".join(sorted(name.split()))     # token-sorted: "Sharma Aarav" == "Aarav Sharma"


def name_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, normalize_name(a), normalize_name(b)).ratio()


def _fmt(v) -> str:
    return "missing" if v is None else str(v)


def _same_text(a, b) -> bool:
    return normalize_name(str(a)) == normalize_name(str(b))


def _check(rule_id, passed, detail="", severity="hard", fields=None) -> CheckResult:
    return CheckResult(rule_id=rule_id, passed=passed, severity=severity,
                       detail=detail, fields=fields or [])


# ---------------------------------------------------------------- checks
def run_checks(
    decl: Declaration,
    id_ex: Optional[IDExtraction],
    cert_ex: Optional[CertificateExtraction],
    registry: Registry,
    cfg: Config = Config(),
    today: Optional[date] = None,
) -> list[CheckResult]:
    today = today or date.today()
    out: list[CheckResult] = []

    # ---------- identity document ----------
    if id_ex is not None:
        idn, name, dob = id_ex.id_number.value, id_ex.full_name.value, id_ex.dob.value

        out.append(_check("id.present_fields", all([idn, name, dob]),
                          "ID is missing a required field" if not all([idn, name, dob]) else "",
                          fields=["id.id_number", "id.full_name", "id.dob"]))

        if idn:
            ok = bool(re.fullmatch(r"[2-9]\d{11}", idn))
            out.append(_check("id.format", ok, f"'{idn}' is not a 12-digit ID" if not ok else "",
                              fields=["id.id_number"]))
            if ok:
                cs = verhoeff_valid(idn)
                out.append(_check("id.checksum", cs, "ID number fails checksum" if not cs else "",
                                  fields=["id.id_number"]))
            if idn != decl.id_number:
                out.append(_check("decl.id_number", False,
                                  f"ID shows {idn}, applicant declared {decl.id_number}",
                                  fields=["id.id_number"]))
            else:
                out.append(_check("decl.id_number", True, fields=["id.id_number"]))

        if dob:
            age = (today - dob).days // 365
            ok = dob <= today and cfg.min_age <= age <= cfg.max_age
            out.append(_check("id.dob_plausible", ok,
                              f"DOB {dob} implies age {age}" if not ok else "",
                              severity="soft", fields=["id.dob"]))
            ok = dob == decl.dob
            out.append(_check("decl.dob", ok,
                              f"ID shows {dob}, declared {decl.dob}" if not ok else "",
                              fields=["id.dob"]))

        if name:
            sim = name_similarity(name, decl.full_name)
            ok = sim >= cfg.name_match_threshold
            out.append(_check("decl.name", ok,
                              f"name on ID '{name}' vs declared '{decl.full_name}' (similarity {sim:.2f})" if not ok else "",
                              fields=["id.full_name"]))

        fn = id_ex.father_name.value
        if fn and decl.father_name:
            sim = name_similarity(fn, decl.father_name)
            ok = sim >= cfg.name_match_threshold
            out.append(_check("decl.father_name", ok,
                              f"father's name '{fn}' vs declared '{decl.father_name}'" if not ok else "",
                              severity="soft", fields=["id.father_name"]))

        # ---------- registry: identity ----------
        if idn and re.fullmatch(r"\d{12}", idn):
            rec = registry.lookup_identity(idn)
            if rec is None:
                out.append(_check("registry.identity_exists", False,
                                  f"ID {idn} not found in registry", fields=["id.id_number"]))
            else:
                out.append(_check("registry.identity_exists", True, fields=["id.id_number"]))
                out.append(_check("registry.identity_active", rec.status == "active",
                                  f"registry status is '{rec.status}'" if rec.status != "active" else "",
                                  fields=["id.id_number"]))
                if name:
                    sim = name_similarity(name, rec.full_name)
                    ok = sim >= cfg.name_match_threshold
                    out.append(_check("registry.identity_name", ok,
                                      f"ID name '{name}' vs registry '{rec.full_name}'" if not ok else "",
                                      fields=["id.full_name"]))
                if dob:
                    ok = dob == rec.dob
                    out.append(_check("registry.identity_dob", ok,
                                      f"ID DOB {dob} vs registry {rec.dob}" if not ok else "",
                                      fields=["id.dob"]))

    # ---------- certificate ----------
    if cert_ex is not None:
        cname = cert_ex.full_name.value
        cno = cert_ex.certificate_no.value
        year = cert_ex.graduation_year.value

        out.append(_check("cert.present_fields", all([cname, cno, year]),
                          "certificate is missing a required field" if not all([cname, cno, year]) else "",
                          fields=["cert.full_name", "cert.certificate_no", "cert.graduation_year"]))

        if cno:
            m = re.fullmatch(r"CERT-(\d{4})-\d{5}", cno)
            out.append(_check("cert.number_format", bool(m),
                              f"'{cno}' does not match the certificate number pattern" if not m else "",
                              fields=["cert.certificate_no"]))
            if m and year:
                ok = int(m.group(1)) == year
                out.append(_check("cert.number_year", ok,
                                  f"certificate number encodes {m.group(1)}, certificate says {year}" if not ok else "",
                                  severity="soft", fields=["cert.certificate_no", "cert.graduation_year"]))

        if year:
            ok = year <= today.year and year - decl.dob.year >= cfg.min_grad_age
            out.append(_check("cert.year_plausible", ok,
                              f"graduation year {year} is implausible for DOB {decl.dob}" if not ok else "",
                              fields=["cert.graduation_year"]))

        if cname:
            sim = name_similarity(cname, decl.full_name)
            ok = sim >= cfg.name_match_threshold
            out.append(_check("decl.cert_name", ok,
                              f"certificate name '{cname}' vs declared '{decl.full_name}'" if not ok else "",
                              fields=["cert.full_name"]))

        for label, extracted, declared, fkey in [
            ("degree", cert_ex.degree.value, decl.degree, "cert.degree"),
            ("university", cert_ex.university.value, decl.university, "cert.university"),
        ]:
            if declared and extracted:
                ok = _same_text(extracted, declared)
                out.append(_check(f"decl.{label}", ok,
                                  f"certificate {label} '{extracted}' vs declared '{declared}'" if not ok else "",
                                  fields=[fkey]))
        if decl.graduation_year and year:
            ok = year == decl.graduation_year
            out.append(_check("decl.graduation_year", ok,
                              f"certificate year {year} vs declared {decl.graduation_year}" if not ok else "",
                              fields=["cert.graduation_year"]))
        if decl.certificate_no and cno:
            ok = cno == decl.certificate_no
            out.append(_check("decl.certificate_no", ok,
                              f"certificate number {cno} vs declared {decl.certificate_no}" if not ok else "",
                              fields=["cert.certificate_no"]))

        # ---------- registry: degree ----------
        if cno:
            rec = registry.lookup_degree(cno)
            if rec is None:
                out.append(_check("registry.degree_exists", False,
                                  f"certificate {cno} not found in registry", fields=["cert.certificate_no"]))
            else:
                out.append(_check("registry.degree_exists", True, fields=["cert.certificate_no"]))
                out.append(_check("registry.degree_valid", rec.status == "valid",
                                  f"registry status is '{rec.status}'" if rec.status != "valid" else "",
                                  fields=["cert.certificate_no"]))
                if cname:
                    ok = name_similarity(cname, rec.full_name) >= cfg.name_match_threshold
                    out.append(_check("registry.degree_name", ok,
                                      f"certificate name '{cname}' vs registry '{rec.full_name}'" if not ok else "",
                                      fields=["cert.full_name"]))
                if year:
                    ok = year == rec.graduation_year
                    out.append(_check("registry.degree_year", ok,
                                      f"certificate year {year} vs registry {rec.graduation_year}" if not ok else "",
                                      fields=["cert.graduation_year"]))
                if cert_ex.university.value:
                    ok = _same_text(cert_ex.university.value, rec.university)
                    out.append(_check("registry.degree_university", ok,
                                      f"certificate university '{cert_ex.university.value}' vs registry '{rec.university}'" if not ok else "",
                                      fields=["cert.university"]))

    # ---------- cross-document ----------
    if id_ex is not None and cert_ex is not None and id_ex.full_name.value and cert_ex.full_name.value:
        sim = name_similarity(id_ex.full_name.value, cert_ex.full_name.value)
        ok = sim >= cfg.name_match_threshold
        out.append(_check("xdoc.name_match", ok,
                          f"ID name '{id_ex.full_name.value}' vs certificate name '{cert_ex.full_name.value}' (similarity {sim:.2f})" if not ok else "",
                          fields=["id.full_name", "cert.full_name"]))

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
    cfg: Config = Config(),
) -> Verdict:
    conf = _field_confidences(id_ex, cert_ex)
    shaky = {k for k, c in conf.items() if c < cfg.min_field_conf}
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

    return Verdict(case_id=case_id, decision=decision, confidence=confidence,
                   reasons=reasons, checks=checks)


def verify(
    decl: Declaration,
    id_ex: Optional[IDExtraction],
    cert_ex: Optional[CertificateExtraction],
    registry: Registry,
    cfg: Config = Config(),
    today: Optional[date] = None,
) -> Verdict:
    checks = run_checks(decl, id_ex, cert_ex, registry, cfg, today)
    return decide(decl.case_id, checks, id_ex, cert_ex, cfg)
