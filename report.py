"""Case report: one Markdown file per verification, readable by a person.

Built from what the store holds (declaration, verdict, extraction, audit trail), so the same
report can be regenerated at any time, including after a human reviewer has resolved the case.
Used by the web UI (view and download) and usable from scripts.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from models import CertificateExtraction, Declaration, IDExtraction, Verdict
from rules import name_similarity

# (declaration field, label, [(document, extraction field), ...]) in the order the UI shows them
SOURCES = [
    ("full_name", "Name", [("id", "full_name"), ("cert", "full_name")]),
    ("dob", "Date of birth", [("id", "dob")]),
    ("id_number", "ID number", [("id", "id_number")]),
    ("father_name", "Father's name", [("id", "father_name")]),
    ("degree", "Degree", [("cert", "degree")]),
    ("university", "University", [("cert", "university")]),
    ("graduation_year", "Graduation year", [("cert", "graduation_year")]),
    ("certificate_no", "Certificate number", [("cert", "certificate_no")]),
]
DOC_LABEL = {"id": "ID", "cert": "Certificate"}
FUZZY = {"full_name", "father_name", "degree", "university"}


def _same(decl_field: str, a, b) -> bool:
    if decl_field in FUZZY:
        return name_similarity(str(a), str(b)) >= 0.85
    return str(a).strip() == str(b).strip()


def field_rows(decl: Declaration, id_ex: Optional[IDExtraction],
               cert_ex: Optional[CertificateExtraction]) -> list[dict]:
    """One row per (declared field, document it was read from): declared vs read, with confidence."""
    docs = {"id": id_ex, "cert": cert_ex}
    rows = []
    for dfield, label, sources in SOURCES:
        declared = getattr(decl, dfield)
        for doc, efield in sources:
            ex = docs[doc]
            if ex is None:
                status, read, conf = "not submitted", None, None
            else:
                f = getattr(ex, efield)
                read, conf = f.value, f.confidence
                if read is None:
                    status = "not read"
                elif declared is None:
                    status = "not declared"
                else:
                    status = "match" if _same(dfield, declared, read) else "differs"
            rows.append({"document": DOC_LABEL[doc], "field": label,
                         "declared": None if declared is None else str(declared),
                         "read": None if read is None else str(read), "confidence": conf, "status": status})
    return rows


def _cell(v) -> str:
    return "—" if v is None or v == "" else str(v).replace("|", "\\|").replace("\n", " ")


def build_report(decl: Declaration, verdict: Verdict, id_ex: Optional[IDExtraction],
                 cert_ex: Optional[CertificateExtraction], meta: Optional[dict] = None,
                 audit: Optional[list[dict]] = None, status: str = "", final_decision: Optional[str] = None) -> str:
    meta = meta or {}
    resolved = next((a for a in reversed(audit or []) if a["event"] == "resolved"), None)
    lines = [
        f"# Verification report: {decl.case_id}", "",
        "> Synthetic demo data. Produced by AIHarness; the AI model only read the documents, "
        "every decision below was made by deterministic rules.", "",
        "| | |", "|---|---|",
        f"| **Automated decision** | **{verdict.decision.value.upper()}** (confidence {verdict.confidence:.0%}) |",
    ]
    if status == "resolved" and resolved:
        import json
        note = json.loads(resolved["detail"]).get("note", "")
        lines.append(f"| **Final decision (human review)** | **{(final_decision or '').upper()}** by {_cell(resolved['actor'])}"
                     f"{' — ' + _cell(note) if note else ''} |")
    elif status == "pending":
        lines.append("| **Status** | Awaiting human review |")
    lines += [
        f"| Applicant | {_cell(decl.full_name)} |",
        f"| Rules configuration | `{verdict.config_version or 'unknown'}` |",
        f"| Extractor | {_cell(meta.get('extractor'))} (prompt `{_cell(meta.get('prompt_version'))}`) |",
        f"| Generated | {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} |",
        "", "## Why", "",
    ]
    lines += [f"- {r}" for r in verdict.reasons]

    lines += ["", "## Declared vs read from the documents", "",
              "| Document | Field | Declared | Read | Confidence | Result |", "|---|---|---|---|---|---|"]
    for r in field_rows(decl, id_ex, cert_ex):
        conf = "—" if r["confidence"] is None else f"{r['confidence']:.0%}"
        lines.append(f"| {r['document']} | {r['field']} | {_cell(r['declared'])} | {_cell(r['read'])} | {conf} | {r['status']} |")

    lines += ["", "## Checks", ""]
    if verdict.checks:
        lines += ["Failed checks first.", "", "| Rule | Result | Severity | Detail |", "|---|---|---|---|"]
        for c in sorted(verdict.checks, key=lambda c: c.passed):
            lines.append(f"| `{c.rule_id}` | {'pass' if c.passed else '**FAIL**'} | {c.severity} | {_cell(c.detail)} |")
    else:
        lines.append("No checks ran (extraction failed).")

    if meta.get("id_sha256") or meta.get("cert_sha256"):
        lines += ["", "## Input fingerprints", "",
                  "The documents themselves are not stored. These SHA-256 hashes let you prove which files were checked.", ""]
        for k, label in (("id_sha256", "ID image"), ("cert_sha256", "Certificate image")):
            if meta.get(k):
                lines.append(f"- {label}: `{meta[k]}`")

    if audit:
        lines += ["", "## Audit trail", "", "| Time (UTC) | Event | Actor | Hash |", "|---|---|---|---|"]
        for a in audit:
            lines.append(f"| {a['ts'].replace('T', ' ')[:19]} | {a['event']} | {_cell(a['actor'])} | `{a['hash'][:12]}` |")
    return "\n".join(lines) + "\n"


def report_for_case(store, case_id: str) -> Optional[str]:
    """Build the report for a stored case, or None if the case does not exist."""
    c = store.get(case_id)
    if c is None:
        return None
    ex = store.get_extraction(case_id) or {}
    return build_report(Declaration.model_validate(c["declaration"]), Verdict.model_validate(c["verdict"]),
                        ex.get("id"), ex.get("cert"), ex.get("meta"), store.audit_log(case_id),
                        c["status"], c["final_decision"])
