"""Label extractor with simulated reading errors, to stress the harness offline.

Each field is misread with probability `p_error`. Half of the misreads are *silent*
(model stays confident), half are *flagged* (confidence drops), because the silent
ones are what could cause a wrong auto-decision.
"""
from __future__ import annotations

import random
from datetime import date

from models import CertificateExtraction, IDExtraction
from .label import LabelExtractor


def _corrupt(v, rng: random.Random):
    if v is None:
        return v
    if isinstance(v, date):
        return v.replace(day=1 if v.day != 1 else 2)
    if isinstance(v, int):
        return v + rng.choice([-1, 1])
    s = str(v)
    i = rng.randrange(len(s))
    return s[:i] + rng.choice("abcdefghijklmnopqrstuvwxyz0123456789") + s[i + 1:]


class NoisyExtractor(LabelExtractor):
    def __init__(self, id_shown, cert_shown, p_error: float = 0.1, seed: int = 0, conf: float = 0.95):
        super().__init__(id_shown, cert_shown, conf)
        self.p, self.rng = p_error, random.Random(seed)
        self.name = f"noisy-simulated(p_error={p_error})"

    @classmethod
    def from_label(cls, label: dict, p_error: float = 0.1, seed: int = 0) -> "NoisyExtractor":
        conf = 0.6 if label.get("degrade") else 0.95
        return cls(label["id_shown"], label["cert_shown"], p_error, seed, conf)

    def _noise(self, ex):
        for name in type(ex).model_fields:
            f = getattr(ex, name)
            if f.value is not None and self.rng.random() < self.p:
                f.value = _corrupt(f.value, self.rng)
                if self.rng.random() < 0.5:
                    f.confidence = 0.3
        return ex

    def extract_id(self, image: bytes, media_type: str = "image/png") -> IDExtraction:
        return self._noise(super().extract_id(image, media_type))

    def extract_certificate(self, image: bytes, media_type: str = "image/png") -> CertificateExtraction:
        return self._noise(super().extract_certificate(image, media_type))
