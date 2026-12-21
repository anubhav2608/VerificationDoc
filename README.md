# AIHarness

An AI document-verification agent with a proper harness around the model: schema-validated vision extraction, a deterministic rules engine, a human-in-the-loop review queue, and an audit log.

> All documents and registry records in this project are **synthetic**. The registry is simulated and designed to be swapped for real sources (e.g. DigiLocker, university verification APIs).

## Status
- [x] Data models (`models.py`)
- [x] Mock registry with Verhoeff-checksummed IDs (`registry.py`)
- [ ] Rules engine
- [ ] Vision extraction
- [ ] Eval suite
- [ ] Review queue + audit log
