"""Generate RULES.md from rules.yaml, so the human-readable rules can never drift from the real ones.

    python ruledocs.py            # rewrite RULES.md
    python ruledocs.py --check    # exit 1 if RULES.md is out of date (used by the tests)
"""
from __future__ import annotations

import sys
from pathlib import Path

from ruleconfig import DEFAULT_PATH, PROTECTED, RULE_TYPES, RuleSet, Thresholds, load_ruleset

OUT = Path(__file__).parent / "RULES.md"

THRESHOLD_HELP = {
    "min_field_conf": "A field the model read below this confidence is treated as possibly misread, so a failure resting on it goes to a human instead of being rejected.",
    "name_match": "Similarity (0 to 1) at which two names count as the same person. Word order and punctuation are ignored.",
    "min_age": "Youngest plausible age for the date of birth on an ID.",
    "max_age": "Oldest plausible age for the date of birth on an ID.",
    "min_grad_age": "Earliest plausible age at graduation.",
}

GROUPS = [
    ("Identity document", lambda r: r.id.startswith("id.") or r.id.startswith("decl.") and r.field and r.field.startswith("id.")),
    ("Registry: identity", lambda r: r.id.startswith("registry.identity")),
    ("Certificate", lambda r: r.id.startswith("cert.") or r.id.startswith("decl.") and (r.field or "").startswith("cert.")),
    ("Registry: degree", lambda r: r.id.startswith("registry.degree")),
    ("Across documents", lambda r: r.id.startswith("xdoc.")),
]


def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def render(rs: RuleSet) -> str:
    out = [
        "# Verification rules",
        "",
        "> Generated from [`rules.yaml`](rules.yaml) by `python ruledocs.py`. **Do not edit by hand**; "
        "change `rules.yaml` and regenerate. A test fails if this file is out of date.",
        "",
        f"**Config version:** `{rs.config_version}` (recorded on every verdict and in the audit log)",
        "",
        "## How rules work",
        "",
        "The AI model only reads fields off the documents. Everything below is plain, deterministic code that "
        "decides what those fields mean. A rule is either:",
        "",
        "- **hard**: if it fails on fields the model read confidently, the case is **rejected**.",
        "- **soft**: if it fails, the case goes to a **human reviewer**.",
        "",
        "In both cases, if the failure rests on a field the model read with low confidence, the case goes to a "
        "human instead, because it may be a misread rather than fraud.",
        "",
        "## Thresholds",
        "",
        "| Setting | Value | Allowed range | Meaning |",
        "|---|---|---|---|",
    ]
    for name, info in Thresholds.model_fields.items():
        lo = next((m.ge for m in info.metadata if hasattr(m, "ge")), None)
        hi = next((m.le for m in info.metadata if hasattr(m, "le")), None)
        out.append(f"| `{name}` | {getattr(rs.thresholds, name)} | {lo} to {hi} | {_cell(THRESHOLD_HELP[name])} |")

    seen: set[str] = set()
    for title, pick in GROUPS:
        rows = [r for r in rs.rules if r.id not in seen and pick(r)]
        if not rows:
            continue
        seen.update(r.id for r in rows)
        out += ["", f"## {title}", "", "| Rule | What it checks | Severity | Status |", "|---|---|---|---|"]
        for r in rows:
            lock = " 🔒" if r.id in PROTECTED else ""
            out.append(f"| `{r.id}`{lock} | {_cell(r.description)} | {r.severity} | {'on' if r.enabled else '**off**'} |")
    leftovers = [r for r in rs.rules if r.id not in seen]
    if leftovers:
        out += ["", "## Other rules", "", "| Rule | What it checks | Severity | Status |", "|---|---|---|---|"]
        out += [f"| `{r.id}` | {_cell(r.description)} | {r.severity} | {'on' if r.enabled else '**off**'} |" for r in leftovers]

    out += ["", "## Protected rules 🔒", "",
            "These cannot be switched off, removed or downgraded to soft; the configuration is rejected on load if they are:", ""]
    out += [f"- `{rid}`: {why}" for rid, why in PROTECTED.items()]
    out += ["", "## Rule types", "", "Rules in `rules.yaml` are assembled from this fixed set of building blocks. "
            "The file can never contain code or expressions.", "", "| Type | Meaning |", "|---|---|"]
    out += [f"| `{t}` | {_cell(d)} |" for t, d in RULE_TYPES.items()]
    return "\n".join(out) + "\n"


def main() -> int:
    text = render(load_ruleset(DEFAULT_PATH))
    if "--check" in sys.argv:
        return 0 if OUT.exists() and OUT.read_text() == text else 1
    OUT.write_text(text)
    print(f"wrote {OUT.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
