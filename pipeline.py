"""End-to-end pipeline: images -> extraction -> rules -> verdict.

Failure policy: if extraction fails, the case goes to a human. The harness never
auto-approves (or auto-rejects) because a model call broke.
"""
from __future__ import annotations

from typing import Optional

from extractors import ExtractionError, Extractor
from models import Declaration, Decision, Verdict
from registry import Registry
from rules import Config, verify
from store import Store


def run_case(
    decl: Declaration,
    id_image: Optional[bytes],
    cert_image: Optional[bytes],
    extractor: Extractor,
    registry: Registry,
    cfg: Config = Config(),
    store: Optional[Store] = None,
) -> Verdict:
    v = _run(decl, id_image, cert_image, extractor, registry, cfg)
    if store is not None:
        store.record(decl, v)
    return v


def _run(decl, id_image, cert_image, extractor, registry, cfg) -> Verdict:
    try:
        id_ex = extractor.extract_id(id_image) if id_image else None
        cert_ex = extractor.extract_certificate(cert_image) if cert_image else None
    except ExtractionError as e:
        return Verdict(case_id=decl.case_id, decision=Decision.REVIEW, confidence=0.0,
                       reasons=[f"extraction failed, routed to human review: {e}"], checks=[])
    return verify(decl, id_ex, cert_ex, registry, cfg)
