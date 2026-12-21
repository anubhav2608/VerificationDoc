"""Offline tests for the rules engine. No API calls; everything is synthetic."""
from __future__ import annotations

from datetime import date

from models import (
    CertificateExtraction, Declaration, Decision, Field_, IDExtraction,
)
from registry import Registry, make_synthetic_id
from rules import verify

TODAY = date(2026, 12, 21)


# ---------------------------------------------------------------- fixtures
def make_registry() -> Registry:
    reg = Registry()
    reg.seed(n=50)
    return reg


def clean_case(reg: Registry, conf: float = 0.95):
    """A genuine applicant: declaration + ID + certificate that all match the registry."""
    row = reg.db.execute("""
        SELECT i.id_number, i.full_name, i.dob, i.father_name,
               d.certificate_no, d.degree, d.university, d.graduation_year
        FROM identity i JOIN degree d ON d.full_name = i.full_name
        WHERE d.graduation_year - CAST(substr(i.dob, 1, 4) AS INTEGER) BETWEEN 21 AND 24
        LIMIT 1""").fetchone()
    dob = date.fromisoformat(row["dob"])

    def f(v):
        return Field_(value=v, confidence=conf)

    decl = Declaration(
        case_id="CASE-1", full_name=row["full_name"], dob=dob, id_number=row["id_number"],
        father_name=row["father_name"], degree=row["degree"], university=row["university"],
        graduation_year=row["graduation_year"], certificate_no=row["certificate_no"])
    id_ex = IDExtraction(full_name=f(row["full_name"]), dob=f(dob),
                         id_number=f(row["id_number"]), father_name=f(row["father_name"]))
    cert_ex = CertificateExtraction(
        full_name=f(row["full_name"]), degree=f(row["degree"]), university=f(row["university"]),
        graduation_year=f(row["graduation_year"]), certificate_no=f(row["certificate_no"]))
    return decl, id_ex, cert_ex


def rules_failed(v):
    return {c.rule_id for c in v.checks if not c.passed}


# ---------------------------------------------------------------- tests
def test_clean_case_approves():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    v = verify(decl, id_ex, cert_ex, reg, today=TODAY)
    assert v.decision == Decision.APPROVE, v.reasons
    assert v.confidence == 0.95


def test_name_word_order_is_tolerated():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    first, last = id_ex.full_name.value.split()
    id_ex.full_name.value = f"{last} {first}"
    assert verify(decl, id_ex, cert_ex, reg, today=TODAY).decision == Decision.APPROVE


def test_id_only_without_certificate_approves():
    reg = make_registry()
    decl, id_ex, _ = clean_case(reg)
    assert verify(decl, id_ex, None, reg, today=TODAY).decision == Decision.APPROVE


def test_tampered_id_digit_rejects():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    real = id_ex.id_number.value
    id_ex.id_number.value = real[:-1] + str((int(real[-1]) + 1) % 10)
    v = verify(decl, id_ex, cert_ex, reg, today=TODAY)
    assert v.decision == Decision.REJECT
    assert "id.checksum" in rules_failed(v)


def test_name_mismatch_with_declaration_rejects_when_confident():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    decl.full_name = "Totally Different"
    v = verify(decl, id_ex, cert_ex, reg, today=TODAY)
    assert v.decision == Decision.REJECT
    assert "decl.name" in rules_failed(v)


def test_same_mismatch_routes_to_review_when_extraction_is_shaky():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    decl.full_name = "Totally Different"
    id_ex.full_name.confidence = 0.60         # model was unsure how it read the name
    cert_ex.full_name.confidence = 0.60
    v = verify(decl, id_ex, cert_ex, reg, today=TODAY)
    assert v.decision == Decision.REVIEW
    assert any("extraction error" in r for r in v.reasons)


def test_id_not_in_registry_rejects():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    import random
    rng = random.Random(7)
    while True:
        fake = make_synthetic_id(rng)         # passes checksum, but not in registry
        if reg.lookup_identity(fake) is None:
            break
    id_ex.id_number.value = fake
    decl.id_number = fake
    v = verify(decl, id_ex, cert_ex, reg, today=TODAY)
    assert v.decision == Decision.REJECT
    assert "registry.identity_exists" in rules_failed(v)
    assert "id.checksum" not in rules_failed(v)


def test_revoked_identity_rejects():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    reg.db.execute("UPDATE identity SET status='revoked' WHERE id_number=?", (decl.id_number,))
    v = verify(decl, id_ex, cert_ex, reg, today=TODAY)
    assert v.decision == Decision.REJECT
    assert "registry.identity_active" in rules_failed(v)


def test_dob_differs_from_registry_rejects():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    id_ex.dob.value = date(id_ex.dob.value.year, 1, 1) if id_ex.dob.value.month != 1 or id_ex.dob.value.day != 1 \
        else date(id_ex.dob.value.year, 2, 2)
    decl.dob = id_ex.dob.value                # applicant claims the doctored date too
    v = verify(decl, id_ex, cert_ex, reg, today=TODAY)
    assert v.decision == Decision.REJECT
    assert "registry.identity_dob" in rules_failed(v)


def test_certificate_name_differs_from_id_rejects():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    cert_ex.full_name.value = "Someone Else"
    v = verify(decl, id_ex, cert_ex, reg, today=TODAY)
    assert v.decision == Decision.REJECT
    assert "xdoc.name_match" in rules_failed(v)


def test_graduation_before_plausible_age_rejects():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    bad_year = decl.dob.year + 10
    cert_ex.graduation_year.value = bad_year
    cert_ex.certificate_no.value = f"CERT-{bad_year}-00001"
    v = verify(decl, id_ex, cert_ex, reg, today=TODAY)
    assert v.decision == Decision.REJECT
    assert "cert.year_plausible" in rules_failed(v)


def test_degree_year_differs_from_registry_rejects():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    cert_ex.graduation_year.value += 1
    decl.graduation_year = cert_ex.graduation_year.value
    v = verify(decl, id_ex, cert_ex, reg, today=TODAY)
    assert v.decision == Decision.REJECT
    assert "registry.degree_year" in rules_failed(v)


def test_soft_failure_routes_to_review():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    decl.father_name = "Unrelated Person"
    v = verify(decl, id_ex, cert_ex, reg, today=TODAY)
    assert v.decision == Decision.REVIEW
    assert "decl.father_name" in rules_failed(v)


def test_all_checks_pass_but_low_confidence_routes_to_review():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    cert_ex.university.confidence = 0.55
    v = verify(decl, id_ex, cert_ex, reg, today=TODAY)
    assert v.decision == Decision.REVIEW
    assert not rules_failed(v)
    assert any("cert.university" in r for r in v.reasons)


def test_every_failed_check_explains_itself():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    decl.full_name = "Totally Different"
    decl.dob = date(1970, 1, 1)
    v = verify(decl, id_ex, cert_ex, reg, today=TODAY)
    assert all(c.detail for c in v.checks if not c.passed)
    assert len(v.reasons) == len([c for c in v.checks if not c.passed and c.severity == "hard"])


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
