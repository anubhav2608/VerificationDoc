"""Field-by-field comparison: declared vs read from ID vs read from certificate vs registry.

The match/mismatch status of each row comes from the rules engine's own check results,
so what the reviewer sees is exactly what the rules decided.
"""
from __future__ import annotations

from typing import Optional

from models import CertificateExtraction, CheckResult, Declaration, IDExtraction
from registry import Registry
from rules import Config

# field -> (label, rule ids that cover it)
FIELDS = {
    "full_name": ("Full name", {"decl.name", "decl.cert_name", "registry.identity_name",
                                "registry.degree_name", "xdoc.name_match"}),
    "dob": ("Date of birth", {"decl.dob", "registry.identity_dob", "id.dob_plausible"}),
    "id_number": ("ID number", {"decl.id_number", "id.format", "id.checksum",
                                "registry.identity_exists", "registry.identity_active"}),
    "father_name": ("Father's name", {"decl.father_name"}),
    "degree": ("Degree", {"decl.degree"}),
    "university": ("University", {"decl.university", "registry.degree_university"}),
    "graduation_year": ("Graduation year", {"decl.graduation_year", "registry.degree_year",
                                            "cert.number_year", "cert.year_plausible"}),
    "certificate_no": ("Certificate no.", {"decl.certificate_no", "cert.number_format",
                                           "registry.degree_exists", "registry.degree_valid"}),
}
ID_FIELDS = {"full_name", "dob", "id_number", "father_name"}
CERT_FIELDS = {"full_name", "degree", "university", "graduation_year", "certificate_no"}


def _s(v) -> Optional[str]:
    return None if v is None else str(v)


def build_comparison(decl: Declaration, id_ex: Optional[IDExtraction],
                     cert_ex: Optional[CertificateExtraction], registry: Registry,
                     checks: list[CheckResult], cfg: Config = Config()) -> list[dict]:
    # look records up by what the applicant declared, falling back to what was read, so the
    # Registry column shows the truth even when a number was misread from the image
    idn = decl.id_number or (id_ex.id_number.value if id_ex else None)
    cno = decl.certificate_no or (cert_ex.certificate_no.value if cert_ex else None)
    ident = registry.lookup_identity(idn) if idn else None
    degree = registry.lookup_degree(cno) if cno else None
    reg = {
        "full_name": (ident.full_name if ident else None) or (degree.full_name if degree else None),
        "dob": ident.dob if ident else None, "id_number": ident.id_number if ident else None,
        "father_name": ident.father_name if ident else None,
        "degree": degree.degree if degree else None, "university": degree.university if degree else None,
        "graduation_year": degree.graduation_year if degree else None,
        "certificate_no": degree.certificate_no if degree else None,
    }
    rows = []
    for key, (label, rules) in FIELDS.items():
        rel = [c for c in checks if c.rule_id in rules]
        failed = [c.rule_id for c in rel if not c.passed]
        status = "unchecked" if not rel else ("mismatch" if failed else "match")
        row = {"field": key, "label": label, "declared": _s(getattr(decl, key)),
               "registry": _s(reg[key]), "status": status, "failed": failed,
               "id": None, "id_conf": None, "cert": None, "cert_conf": None, "shaky": False}
        for ex, tag, owned in ((id_ex, "id", ID_FIELDS), (cert_ex, "cert", CERT_FIELDS)):
            if ex is not None and key in owned:
                f = getattr(ex, key)
                row[tag], row[f"{tag}_conf"] = _s(f.value), f.confidence
                if f.value is not None and f.confidence < cfg.min_field_conf:
                    row["shaky"] = True
        rows.append(row)
    return rows
