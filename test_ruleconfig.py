"""Tests for configurable rules: validation, protected floor, behaviour changes, versioning, docs sync."""
from __future__ import annotations

import copy

import yaml

from models import Decision
from ruleconfig import (
    DEFAULT_PATH, PROTECTED, ConfigError, default_ruleset, load_ruleset, ruleset_from_dict,
)
from ruledocs import OUT, render
from rules import verify
from test_rules import TODAY, clean_case, make_registry, rules_failed


def base() -> dict:
    return yaml.safe_load(DEFAULT_PATH.read_text())


def rule(data: dict, rid: str) -> dict:
    return next(r for r in data["rules"] if r["id"] == rid)


def rejected(data: dict, needle: str) -> None:
    try:
        ruleset_from_dict(data)
    except ConfigError as e:
        assert needle in str(e), f"expected '{needle}' in: {e}"
        return
    raise AssertionError(f"config was accepted but should fail with '{needle}'")


# ---------------------------------------------------------------- loading and validation
def test_default_config_loads_and_has_protected_rules():
    rs = load_ruleset()
    assert len(rs.rules) == 27 and rs.config_version.startswith("default@v1+")
    assert set(PROTECTED) <= {r.id for r in rs.active}


def test_protected_rules_cannot_be_disabled_removed_or_softened():
    d = base(); rule(d, "id.checksum")["enabled"] = False
    rejected(d, "protected rule 'id.checksum'")
    d = base(); rule(d, "registry.identity_exists")["severity"] = "soft"
    rejected(d, "must stay enabled and hard")
    d = base(); d["rules"] = [r for r in d["rules"] if r["id"] != "registry.degree_valid"]
    rejected(d, "protected rule 'registry.degree_valid' is missing")


def test_thresholds_cannot_be_loosened_past_the_floor():
    for key, bad in (("name_match", 0.5), ("min_field_conf", 0.3), ("max_age", 500)):
        d = base(); d["thresholds"][key] = bad
        rejected(d, key)
    d = base(); d["thresholds"].update(min_age=50, max_age=40)
    rejected(d, "min_age must be less than max_age")


def test_malformed_rules_are_rejected_with_a_clear_message():
    d = base(); rule(d, "decl.name")["type"] = "run_python"
    rejected(d, "rules.")
    d = base(); rule(d, "id.format")["pattern"] = "[unclosed"
    rejected(d, "not a valid regular expression")
    d = base(); rule(d, "decl.name")["field"] = "id.shoe_size"
    rejected(d, "unknown document field 'id.shoe_size'")
    d = base(); rule(d, "decl.name")["declared"] = "favourite_colour"
    rejected(d, "unknown declaration field")
    d = base(); del rule(d, "decl.name")["compare"]
    rejected(d, "needs: compare")
    d = base(); rule(d, "id.format")["declared"] = "full_name"
    rejected(d, "does not use: declared")
    d = base(); rule(d, "id.format")["exec"] = "os.system('x')"      # unknown key: no code can sneak in
    rejected(d, "exec")
    d = base(); d["rules"].append(copy.deepcopy(rule(d, "decl.name")))
    rejected(d, "duplicate rule ids")
    d = base(); rule(d, "registry.identity_name")["record_field"] = "shoe_size"
    rejected(d, "has no field")


def test_unreadable_files_raise_config_error(tmp_path=None):
    import tempfile, pathlib
    with tempfile.TemporaryDirectory() as t:
        p = pathlib.Path(t) / "bad.yaml"
        p.write_text("rules: [unclosed")
        for path in (p, pathlib.Path(t) / "missing.yaml"):
            try:
                load_ruleset(path); assert False
            except ConfigError:
                pass
        p.write_text("- just\n- a list\n")
        try:
            load_ruleset(p); assert False
        except ConfigError as e:
            assert "mapping" in str(e)


# ---------------------------------------------------------------- configuration changes behaviour
def test_default_config_is_what_the_engine_uses():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    v = verify(decl, id_ex, cert_ex, reg, today=TODAY)
    assert v.decision == Decision.APPROVE and v.config_version == default_ruleset().config_version


def test_raising_a_threshold_changes_the_verdict():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    decl.full_name = decl.full_name + "a"                      # one stray letter: "Kabir Guptaa"
    assert verify(decl, id_ex, cert_ex, reg, today=TODAY).decision == Decision.APPROVE
    d = base(); d["thresholds"]["name_match"] = 1.0
    strict = ruleset_from_dict(d)
    v = verify(decl, id_ex, cert_ex, reg, strict, today=TODAY)
    assert v.decision == Decision.REJECT and "decl.name" in rules_failed(v)


def test_changing_severity_changes_routing():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    decl.father_name = "Unrelated Person"
    assert verify(decl, id_ex, cert_ex, reg, today=TODAY).decision == Decision.REVIEW      # soft by default
    d = base(); rule(d, "decl.father_name")["severity"] = "hard"
    assert verify(decl, id_ex, cert_ex, reg, ruleset_from_dict(d), today=TODAY).decision == Decision.REJECT


def test_disabling_a_rule_removes_its_check():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    decl.father_name = "Unrelated Person"
    d = base(); rule(d, "decl.father_name")["enabled"] = False
    v = verify(decl, id_ex, cert_ex, reg, ruleset_from_dict(d), today=TODAY)
    assert v.decision == Decision.APPROVE
    assert "decl.father_name" not in {c.rule_id for c in v.checks}


def test_a_new_rule_needs_no_code():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    id_ex.father_name.value = decl.father_name + "a"           # near-miss on the father's name
    assert verify(decl, id_ex, cert_ex, reg, today=TODAY).decision == Decision.APPROVE
    d = base()
    d["rules"].append({"id": "decl.father_name_strict", "type": "matches_declared",
                       "description": "Father's name must match almost exactly.",
                       "field": "id.father_name", "declared": "father_name",
                       "compare": "name", "threshold": 0.99})
    v = verify(decl, id_ex, cert_ex, reg, ruleset_from_dict(d), today=TODAY)
    assert v.decision == Decision.REJECT and "decl.father_name_strict" in rules_failed(v)


def test_rules_for_a_missing_document_are_skipped():
    reg = make_registry()
    decl, id_ex, _ = clean_case(reg)
    v = verify(decl, id_ex, None, reg, today=TODAY)
    ids = {c.rule_id for c in v.checks}
    assert "id.checksum" in ids and not any(i.startswith(("cert.", "registry.degree", "xdoc.")) for i in ids)


# ---------------------------------------------------------------- versioning
def test_config_version_tracks_behaviour_not_wording():
    a = default_ruleset().config_version
    d = base(); rule(d, "decl.name")["description"] = "Reworded description only."
    assert ruleset_from_dict(d).config_version == a
    d = base(); d["thresholds"]["name_match"] = 0.9
    assert ruleset_from_dict(d).config_version != a
    d = base(); rule(d, "decl.father_name")["enabled"] = False
    assert ruleset_from_dict(d).config_version != a
    d = base(); d["version"] = 2
    assert ruleset_from_dict(d).config_version.startswith("default@v2+")


def test_verdicts_record_which_config_produced_them():
    reg = make_registry()
    decl, id_ex, cert_ex = clean_case(reg)
    d = base(); d["name"], d["version"] = "strict", 3; d["thresholds"]["name_match"] = 0.95
    cfg = ruleset_from_dict(d)
    v = verify(decl, id_ex, cert_ex, reg, cfg, today=TODAY)
    assert v.config_version == cfg.config_version and v.config_version.startswith("strict@v3+")


# ---------------------------------------------------------------- docs cannot drift
def test_rules_md_is_in_sync_with_rules_yaml():
    assert OUT.exists(), "run: python ruledocs.py"
    assert OUT.read_text() == render(load_ruleset(DEFAULT_PATH)), "RULES.md is stale: run python ruledocs.py"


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
