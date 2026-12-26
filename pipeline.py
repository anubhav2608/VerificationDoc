"""End-to-end pipeline: images -> extraction -> rules -> verdict.

Failure policy: if extraction fails, the case goes to a human. The harness never
auto-approves (or auto-rejects) because a model call broke.
"""
from __future__ import annotations

from typing import Optional

from extractors import ExtractionError, Extractor
from models import CertificateExtraction, Declaration, Decision, IDExtraction, Verdict
from registry import Registry
from ruleconfig import RuleSet, default_ruleset
from rules import verify
from store import Store


def extract_documents(id_image: Optional[bytes], cert_image: Optional[bytes], extractor: Extractor,
                      id_type: str = "image/png", cert_type: str = "image/png",
                      ) -> tuple[Optional[IDExtraction], Optional[CertificateExtraction]]:
    """Run the extractor over whichever documents were submitted. Raises ExtractionError."""
    id_ex = extractor.extract_id(id_image, id_type) if id_image else None
    cert_ex = extractor.extract_certificate(cert_image, cert_type) if cert_image else None
    return id_ex, cert_ex


def failed_extraction_verdict(case_id: str, error, cfg: Optional[RuleSet] = None) -> Verdict:
    cfg = cfg or default_ruleset()
    return Verdict(case_id=case_id, decision=Decision.REVIEW, confidence=0.0, checks=[],
                   reasons=[f"extraction failed, routed to human review: {error}"],
                   config_version=cfg.config_version)


def run_case(
    decl: Declaration,
    id_image: Optional[bytes],
    cert_image: Optional[bytes],
    extractor: Extractor,
    registry: Registry,
    cfg: Optional[RuleSet] = None,
    store: Optional[Store] = None,
) -> Verdict:
    v, id_ex, cert_ex, error = _run(decl, id_image, cert_image, extractor, registry, cfg)
    if store is not None:
        meta = {"extractor": extractor.name, "prompt_version": extractor.prompt_version}
        if error:
            meta["error"] = str(error)
        store.record_extraction(decl.case_id, id_ex, cert_ex, meta)
        store.record(decl, v)
    return v


def _run(decl, id_image, cert_image, extractor, registry, cfg):
    try:
        id_ex, cert_ex = extract_documents(id_image, cert_image, extractor)
    except ExtractionError as e:
        return failed_extraction_verdict(decl.case_id, e, cfg), None, None, e
    return verify(decl, id_ex, cert_ex, registry, cfg), id_ex, cert_ex, None
