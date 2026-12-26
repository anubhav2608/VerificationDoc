"""Offline tests for the review queue and audit log."""
from __future__ import annotations

import random
import threading
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

from extractors import LabelExtractor
from generator import build_case, sample_people
from models import Declaration
from pipeline import run_case
from registry import Registry
from review_app import make_handler
from store import Store


def _run(store, scenario, cid):
    reg = Registry(); reg.seed(n=50)
    c = build_case(sample_people(reg)[0], reg, random.Random(1), scenario, cid)
    decl = Declaration.model_validate(c["label"]["declaration"])
    return run_case(decl, c["id_png"], c["cert_png"], LabelExtractor.from_label(c["label"]), reg, store=store)


def test_review_cases_queue_and_auto_cases_close():
    s = Store(":memory:")
    _run(s, "genuine", "g1")
    assert s.get("g1")["status"] == "closed" and s.pending() == []
    for sc in ("xdoc_mismatch", "tampered_name", "bad_checksum"):
        _run(s, sc, sc)
    assert all(c["status"] in ("pending", "closed") for c in map(s.get, ("xdoc_mismatch", "tampered_name", "bad_checksum")))


def _queued(s):
    from models import Verdict, Decision
    d = Declaration(case_id="r1", full_name="A B", dob="2000-01-01", id_number="1" * 12)
    s.record(d, Verdict(case_id="r1", decision=Decision.REVIEW, confidence=.4, reasons=["low confidence"], checks=[]))


def test_resolve_flow_and_rules():
    s = Store(":memory:"); _queued(s)
    assert [c["case_id"] for c in s.pending()] == ["r1"]
    for bad in (("r1", "", "approve"), ("r1", "bob", "maybe"), ("nope", "bob", "approve")):
        try:
            s.resolve(*bad); assert False
        except (ValueError, KeyError):
            pass
    s.resolve("r1", "bob", "reject", "mismatch")
    assert s.get("r1")["final_decision"] == "reject" and s.pending() == []
    try:
        s.resolve("r1", "bob", "approve"); assert False      # cannot resolve twice
    except ValueError:
        pass
    assert [r["event"] for r in s.audit_log("r1")] == ["verdict", "queued", "resolved"]


def test_queue_shows_what_matched_and_what_did_not():
    s = Store(":memory:")
    _run(s, "tampered_dob", "t1")
    comp = {r["field"]: r for r in s.get("t1")["comparison"]}
    assert comp["dob"]["status"] == "mismatch" and comp["dob"]["registry"] != comp["dob"]["id"]
    assert comp["full_name"]["status"] == "match" and comp["certificate_no"]["status"] == "match"
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(s))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    q = urllib.request.urlopen(base + "/?view=all").read().decode()
    assert "differ" in q and "Date of birth" in q
    page = urllib.request.urlopen(base + "/case/t1").read().decode()
    assert "Read from ID" in page and "✗ differs" in page and "✓ match" in page
    srv.shutdown()


def test_old_database_without_comparison_column_still_opens(tmp_path=None):
    import sqlite3, tempfile, os
    f = os.path.join(tempfile.mkdtemp(), "old.db")
    db = sqlite3.connect(f)
    db.executescript("CREATE TABLE cases(case_id TEXT PRIMARY KEY, declaration TEXT, verdict TEXT, status TEXT, final_decision TEXT, created TEXT);")
    db.commit(); db.close()
    assert Store(f).cases() == []


def test_audit_chain_detects_tampering():
    s = Store(":memory:"); _queued(s)
    s.resolve("r1", "bob", "approve")
    assert s.verify_chain()
    s.db.execute("UPDATE audit SET actor='mallory' WHERE event='resolved'")
    assert not s.verify_chain()
    s3 = Store(":memory:"); _queued(s3); s3.resolve("r1", "bob", "approve")
    s3.db.execute("DELETE FROM audit WHERE event='queued'")
    assert not s3.verify_chain()


def test_web_ui_end_to_end_and_escaping():
    s = Store(":memory:")
    from models import Verdict, Decision
    d = Declaration(case_id="x1", full_name="<script>alert(1)</script>", dob="2000-01-01", id_number="1" * 12)
    s.record(d, Verdict(case_id="x1", decision=Decision.REVIEW, confidence=.3, reasons=["r"], checks=[]))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(s))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    page = urllib.request.urlopen(base + "/").read().decode()
    assert "<script>" not in page and "&lt;script&gt;" in page
    body = urllib.parse.urlencode({"case_id": "x1", "reviewer": "ann", "decision": "approve", "note": "ok"}).encode()
    urllib.request.urlopen(base + "/resolve", body)
    assert s.get("x1")["final_decision"] == "approve"
    assert "intact" in urllib.request.urlopen(base + "/audit").read().decode()
    srv.shutdown()


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t(); print("PASS ", t.__name__)
    print(f"{len(tests)}/{len(tests)} passed")
