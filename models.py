"""Data models for the document verification agent.

Three groups:
  1. Declaration      - what the applicant claims (form input)
  2. Extraction       - what the vision model read from the documents
  3. Verdict          - the rules engine's output
All data used with this project is synthetic.
"""
from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Generic, Optional, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


# ---------- 1. Declaration (applicant's claims) ----------
class Declaration(BaseModel):
    case_id: str
    full_name: str
    dob: date
    id_number: str                      # 12-digit, Aadhaar-style
    father_name: Optional[str] = None
    degree: Optional[str] = None
    university: Optional[str] = None
    graduation_year: Optional[int] = None
    certificate_no: Optional[str] = None


# ---------- 2. Extraction (vision model output) ----------
class Field_(BaseModel, Generic[T]):
    """One extracted value plus the model's self-reported confidence (0-1)."""
    value: Optional[T] = None
    confidence: float = Field(ge=0, le=1, default=0.0)


class IDExtraction(BaseModel):
    full_name: Field_[str]
    dob: Field_[date]
    id_number: Field_[str]
    father_name: Field_[str] = Field_[str]()


class CertificateExtraction(BaseModel):
    full_name: Field_[str]
    degree: Field_[str]
    university: Field_[str]
    graduation_year: Field_[int]
    certificate_no: Field_[str]


# ---------- Registry (simulated source of truth) ----------
class IdentityRecord(BaseModel):
    id_number: str
    full_name: str
    dob: date
    father_name: Optional[str] = None
    status: str = "active"              # active | revoked


class DegreeRecord(BaseModel):
    certificate_no: str
    full_name: str
    degree: str
    university: str
    graduation_year: int
    status: str = "valid"               # valid | revoked


# ---------- 3. Verdict ----------
class Decision(str, Enum):
    APPROVE = "approve"
    REJECT = "reject"
    REVIEW = "review"


class CheckResult(BaseModel):
    rule_id: str                        # e.g. "id.checksum", "xdoc.name_match"
    passed: bool
    severity: str = "hard"              # hard = can reject, soft = pushes to review
    detail: str = ""
    fields: list[str] = Field(default_factory=list)  # extracted fields this check relied on,
                                                     # e.g. ["id.full_name"]; used to downgrade
                                                     # a reject to review when extraction was shaky


class Verdict(BaseModel):
    case_id: str
    decision: Decision
    confidence: float = Field(ge=0, le=1)
    reasons: list[str]
    checks: list[CheckResult]
    config_version: str = ""            # which rules.yaml produced this verdict (audit trail)
