"""Rule configuration: schema, validation, loading and versioning.

Rules live in `rules.yaml` and are assembled from a FIXED set of building blocks
(see RULE_TYPES). The YAML can tune thresholds, switch rules on or off, change
severity and re-wire which fields a rule looks at, but it can never contain code
or expressions. A bad file is rejected on load with a readable error, so a typo
cannot silently weaken the checks.

Protected floor: PROTECTED rules (checksum and registry existence/status) must be
present, enabled and hard. Threshold bounds also stop them being loosened past a
sane limit.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from models import (
    CertificateExtraction, Declaration, DegreeRecord, IDExtraction, IdentityRecord,
)

DEFAULT_PATH = Path(__file__).parent / "rules.yaml"

PROTECTED = {
    "id.checksum": "an ID number that fails its checksum is a strong forgery signal",
    "registry.identity_exists": "an ID the registry has never issued cannot be trusted",
    "registry.identity_active": "revoked identities must never pass",
    "registry.degree_exists": "a certificate the university has no record of cannot be trusted",
    "registry.degree_valid": "revoked certificates must never pass",
}

RULE_TYPES = {
    "required_fields": "every listed field was found on the document",
    "pattern": "a field matches an expected format",
    "checksum": "an ID number passes its checksum (Verhoeff)",
    "matches_declared": "a field on the document matches what the applicant declared",
    "age_in_range": "a date of birth implies a plausible age",
    "graduation_plausible": "a graduation year is not in the future and is a plausible age after birth",
    "number_encodes_year": "a certificate number's embedded year equals the printed year",
    "registry_exists": "the record exists in the registry",
    "registry_status": "the registry record has the expected status (e.g. active, valid)",
    "registry_matches": "a field on the document matches the registry record",
    "cross_doc_match": "a field on one document matches the same field on the other",
}

# parameters each type may use (anything else set on a rule is an error)
ALLOWED: dict[str, set[str]] = {
    "required_fields": {"fields"},
    "pattern": {"field", "pattern"},
    "checksum": {"field", "algorithm", "only_if_pattern"},
    "matches_declared": {"field", "declared", "compare", "threshold"},
    "age_in_range": {"field"},
    "graduation_plausible": {"year_field"},
    "number_encodes_year": {"number_field", "year_field", "pattern"},
    "registry_exists": {"registry", "key_field", "key_pattern"},
    "registry_status": {"registry", "key_field", "ok_status"},
    "registry_matches": {"registry", "key_field", "field", "record_field", "compare", "threshold"},
    "cross_doc_match": {"field", "other_field", "threshold"},
}
REQUIRED: dict[str, set[str]] = {
    "required_fields": {"fields"},
    "pattern": {"field", "pattern"},
    "checksum": {"field"},
    "matches_declared": {"field", "declared", "compare"},
    "age_in_range": {"field"},
    "graduation_plausible": {"year_field"},
    "number_encodes_year": {"number_field", "year_field", "pattern"},
    "registry_exists": {"registry", "key_field"},
    "registry_status": {"registry", "key_field", "ok_status"},
    "registry_matches": {"registry", "key_field", "field", "record_field", "compare"},
    "cross_doc_match": {"field", "other_field"},
}
PARAMS = sorted(set().union(*ALLOWED.values()))

EXTRACTED_FIELDS = ({f"id.{k}" for k in IDExtraction.model_fields}
                    | {f"cert.{k}" for k in CertificateExtraction.model_fields})
DECLARED_FIELDS = set(Declaration.model_fields) - {"case_id"}
RECORD_FIELDS = {"identity": set(IdentityRecord.model_fields), "degree": set(DegreeRecord.model_fields)}
FIELD_PARAMS = ("field", "other_field", "key_field", "number_field", "year_field")


class ConfigError(ValueError):
    """rules.yaml is invalid. The message says what and where."""


class Thresholds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min_field_conf: float = Field(0.85, ge=0.60, le=1.0)   # below this a field is "shaky" -> review
    name_match: float = Field(0.85, ge=0.70, le=1.0)       # name similarity needed to count as a match
    min_age: int = Field(18, ge=0, le=120)
    max_age: int = Field(100, ge=1, le=120)
    min_grad_age: int = Field(17, ge=10, le=40)            # earliest plausible graduation age

    @model_validator(mode="after")
    def _ages(self):
        if self.min_age >= self.max_age:
            raise ValueError("min_age must be less than max_age")
        return self


class RuleSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
    type: Literal[tuple(RULE_TYPES)]            # type: ignore[valid-type]
    description: str = Field(min_length=5)
    severity: Literal["hard", "soft"] = "hard"
    enabled: bool = True
    # ---- type-specific parameters
    fields: Optional[list[str]] = None
    field: Optional[str] = None
    other_field: Optional[str] = None
    key_field: Optional[str] = None
    number_field: Optional[str] = None
    year_field: Optional[str] = None
    declared: Optional[str] = None
    record_field: Optional[str] = None
    registry: Optional[Literal["identity", "degree"]] = None
    compare: Optional[Literal["exact", "name", "text", "int"]] = None
    algorithm: Optional[Literal["verhoeff"]] = None
    pattern: Optional[str] = None
    only_if_pattern: Optional[str] = None
    key_pattern: Optional[str] = None
    ok_status: Optional[str] = None
    threshold: Optional[float] = Field(None, ge=0.70, le=1.0)

    @model_validator(mode="after")
    def _check_params(self):
        given = {p for p in PARAMS if getattr(self, p) not in (None, [], "")}
        missing = REQUIRED[self.type] - given
        if missing:
            raise ValueError(f"type '{self.type}' needs: {', '.join(sorted(missing))}")
        extra = given - ALLOWED[self.type]
        if extra:
            raise ValueError(f"type '{self.type}' does not use: {', '.join(sorted(extra))}")
        for p in ("pattern", "only_if_pattern", "key_pattern"):
            if getattr(self, p):
                try:
                    re.compile(getattr(self, p))
                except re.error as e:
                    raise ValueError(f"{p} is not a valid regular expression: {e}")
        for ref in self.touched_fields():
            if ref not in EXTRACTED_FIELDS:
                raise ValueError(f"unknown document field '{ref}' (valid: {', '.join(sorted(EXTRACTED_FIELDS))})")
        if self.declared and self.declared not in DECLARED_FIELDS:
            raise ValueError(f"unknown declaration field '{self.declared}'")
        if self.record_field and self.record_field not in RECORD_FIELDS[self.registry]:
            raise ValueError(f"registry '{self.registry}' has no field '{self.record_field}'")
        return self

    def touched_fields(self) -> list[str]:
        out = list(self.fields or [])
        out += [getattr(self, p) for p in FIELD_PARAMS if getattr(self, p)]
        return out

    def docs(self) -> set[str]:
        return {f.split(".", 1)[0] for f in self.touched_fields()}


class RuleSet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = "default"
    version: int = Field(1, ge=1)
    thresholds: Thresholds = Field(default_factory=Thresholds)
    rules: list[RuleSpec]

    @model_validator(mode="after")
    def _floor(self):
        ids = [r.id for r in self.rules]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"duplicate rule ids: {', '.join(dupes)}")
        by_id = {r.id: r for r in self.rules}
        for pid, why in PROTECTED.items():
            r = by_id.get(pid)
            if r is None:
                raise ValueError(f"protected rule '{pid}' is missing ({why})")
            if not r.enabled or r.severity != "hard":
                raise ValueError(f"protected rule '{pid}' must stay enabled and hard ({why})")
        return self

    @property
    def active(self) -> list[RuleSpec]:
        return [r for r in self.rules if r.enabled]

    @property
    def config_version(self) -> str:
        """name@vN+hash. The hash covers behaviour only, so fixing a typo in a description keeps the version."""
        body = self.model_dump(mode="json", exclude={"rules": {"__all__": {"description"}}})
        digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:10]
        return f"{self.name}@v{self.version}+{digest}"


def ruleset_from_dict(data: dict) -> RuleSet:
    try:
        return RuleSet.model_validate(data)
    except ValidationError as e:
        lines = []
        for err in e.errors():
            where = ".".join(str(p) for p in err["loc"] if p != "__root__")
            msg = err["msg"].removeprefix("Value error, ")
            lines.append(f"  - {where}: {msg}" if where else f"  - {msg}")
        raise ConfigError("invalid rules configuration:\n" + "\n".join(lines)) from None


def load_ruleset(path: str | Path = DEFAULT_PATH) -> RuleSet:
    try:
        data = yaml.safe_load(Path(path).read_text())
    except (OSError, yaml.YAMLError) as e:
        raise ConfigError(f"cannot read {path}: {e}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a mapping at the top level")
    return ruleset_from_dict(data)


@lru_cache(maxsize=1)
def default_ruleset() -> RuleSet:
    """The active configuration: $RULES_FILE if set, otherwise rules.yaml next to this module."""
    return load_ruleset(os.environ.get("RULES_FILE") or DEFAULT_PATH)
