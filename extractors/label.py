"""Simulated extractor that 'reads' a document from its ground-truth label.

Used for offline tests of the rules engine and pipeline: it removes model noise so
that any failure is a harness bug, not an extraction error. It ignores the image.
"""
from __future__ import annotations

from models import CertificateExtraction, IDExtraction


def _wrap(value, conf: float) -> dict:
    return {"value": value, "confidence": conf if value is not None else 0.0}


class LabelExtractor:
    prompt_version = "n/a"

    def __init__(self, id_shown: dict, cert_shown: dict, conf: float = 0.95):
        self.id_shown, self.cert_shown, self.conf = id_shown, cert_shown, conf
        self.name = f"label-simulated(conf={conf})"

    @classmethod
    def from_label(cls, label: dict) -> "LabelExtractor":
        # degraded scans are read less confidently, as a real model would
        conf = 0.6 if label.get("degrade") else 0.95
        return cls(label["id_shown"], label["cert_shown"], conf)

    def extract_id(self, image: bytes, media_type: str = "image/png") -> IDExtraction:
        s = self.id_shown
        return IDExtraction.model_validate({k: _wrap(s.get(k), self.conf)
                                            for k in ("full_name", "dob", "id_number", "father_name")})

    def extract_certificate(self, image: bytes, media_type: str = "image/png") -> CertificateExtraction:
        s = self.cert_shown
        return CertificateExtraction.model_validate({k: _wrap(s.get(k), self.conf) for k in (
            "full_name", "degree", "university", "graduation_year", "certificate_no")})
