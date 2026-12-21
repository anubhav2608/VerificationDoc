# AIHarness

An AI document-verification agent with a proper harness around the model: schema-validated vision extraction, a deterministic rules engine, a human-in-the-loop review queue, and an audit log.

> All documents and registry records in this project are **synthetic**. The registry is simulated and designed to be swapped for real sources (e.g. DigiLocker, university verification APIs).

## How the verdict is decided
The model only extracts fields; every trust decision is made by deterministic code in `rules.py`.

| Situation | Decision |
|---|---|
| A hard check fails on fields the model read confidently (bad checksum, registry miss, revoked record, mismatch with declaration) | **reject** |
| A hard check fails, but it rests on a low-confidence field (possible misread, not necessarily fraud) | **review** |
| A soft check fails (e.g. father's name mismatch) | **review** |
| All checks pass but some field was read with low confidence | **review** |
| All checks pass, all fields confident | **approve** |

Run the tests with `python test_rules.py` (pydantic is the only dependency).

## Status
- [x] Data models (`models.py`)
- [x] Mock registry with Verhoeff-checksummed IDs (`registry.py`)
- [x] Rules engine with confidence-aware routing (`rules.py`, 15 offline tests in `test_rules.py`)
- [ ] Vision extraction
- [ ] Eval suite
- [ ] Review queue + audit log
