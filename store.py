"""Review queue + tamper-evident audit log (SQLite, stdlib only).

Every event is appended to `audit` with a SHA-256 hash chained to the previous row,
so edits or deletions of history are detectable via `verify_chain()`.
Cases whose verdict is REVIEW enter the queue as 'pending'; a human resolves them
to approve/reject. Auto decisions are logged as 'closed'.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from typing import Optional

from models import CertificateExtraction, Declaration, Decision, IDExtraction, Verdict

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases(
  case_id TEXT PRIMARY KEY, declaration TEXT NOT NULL, verdict TEXT NOT NULL,
  status TEXT NOT NULL, final_decision TEXT, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, case_id TEXT NOT NULL,
  event TEXT NOT NULL, actor TEXT NOT NULL, detail TEXT NOT NULL,
  prev_hash TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS extractions(
  case_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str = "audit.db"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # ---- audit
    def _log(self, case_id: str, event: str, actor: str, detail: dict) -> None:
        last = self.db.execute("SELECT hash FROM audit ORDER BY id DESC LIMIT 1").fetchone()
        prev = last["hash"] if last else "genesis"
        ts, d = _now(), json.dumps(detail, sort_keys=True)
        h = hashlib.sha256("|".join([prev, ts, case_id, event, actor, d]).encode()).hexdigest()
        self.db.execute(
            "INSERT INTO audit(ts,case_id,event,actor,detail,prev_hash,hash) VALUES(?,?,?,?,?,?,?)",
            (ts, case_id, event, actor, d, prev, h))

    def audit_log(self, case_id: Optional[str] = None) -> list[dict]:
        q, a = "SELECT * FROM audit", ()
        if case_id:
            q, a = q + " WHERE case_id=?", (case_id,)
        return [dict(r) for r in self.db.execute(q + " ORDER BY id", a)]

    def verify_chain(self) -> bool:
        prev = "genesis"
        for r in self.db.execute("SELECT * FROM audit ORDER BY id"):
            h = hashlib.sha256("|".join([prev, r["ts"], r["case_id"], r["event"],
                                         r["actor"], r["detail"]]).encode()).hexdigest()
            if r["prev_hash"] != prev or r["hash"] != h:
                return False
            prev = h
        return True

    # ---- cases / queue
    def record(self, decl: Declaration, verdict: Verdict) -> str:
        """Store a pipeline verdict. Returns the case status: 'pending' or 'closed'."""
        pending = verdict.decision == Decision.REVIEW
        status = "pending" if pending else "closed"
        final = None if pending else verdict.decision.value
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO cases(case_id,declaration,verdict,status,final_decision,created)"
                " VALUES(?,?,?,?,?,?)",
                (decl.case_id, decl.model_dump_json(), verdict.model_dump_json(),
                 status, final, _now()))
            self._log(decl.case_id, "verdict", "pipeline",
                      {"decision": verdict.decision.value, "confidence": verdict.confidence,
                       "reasons": verdict.reasons, "config_version": verdict.config_version})
            if pending:
                self._log(decl.case_id, "queued", "pipeline", {})
        return status

    def record_extraction(self, case_id: str, id_ex: Optional[IDExtraction],
                          cert_ex: Optional[CertificateExtraction], meta: dict) -> None:
        """Keep what the model read (not the images) and log who read it, with which prompt and input hashes."""
        payload = {"id": id_ex.model_dump(mode="json") if id_ex else None,
                   "cert": cert_ex.model_dump(mode="json") if cert_ex else None, "meta": meta}
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO extractions VALUES(?,?)", (case_id, json.dumps(payload)))
            self._log(case_id, "extracted", str(meta.get("extractor", "unknown")), meta)

    def get_extraction(self, case_id: str) -> Optional[dict]:
        r = self.db.execute("SELECT payload FROM extractions WHERE case_id=?", (case_id,)).fetchone()
        if r is None:
            return None
        p = json.loads(r["payload"])
        return {"id": IDExtraction.model_validate(p["id"]) if p["id"] else None,
                "cert": CertificateExtraction.model_validate(p["cert"]) if p["cert"] else None,
                "meta": p["meta"]}

    def pending(self) -> list[dict]:
        return [self._case(r) for r in self.db.execute(
            "SELECT * FROM cases WHERE status='pending' ORDER BY created, case_id")]

    def cases(self, status: Optional[str] = None) -> list[dict]:
        q, a = "SELECT * FROM cases", ()
        if status:
            q, a = q + " WHERE status=?", (status,)
        return [self._case(r) for r in self.db.execute(q + " ORDER BY created DESC, case_id", a)]

    def counts(self) -> dict:
        c = {"pending": 0, "resolved": 0, "closed": 0}
        for r in self.db.execute("SELECT status, COUNT(*) n FROM cases GROUP BY status"):
            c[r["status"]] = r["n"]
        return c

    def get(self, case_id: str) -> Optional[dict]:
        r = self.db.execute("SELECT * FROM cases WHERE case_id=?", (case_id,)).fetchone()
        return self._case(r) if r else None

    @staticmethod
    def _case(r) -> dict:
        return {"case_id": r["case_id"], "status": r["status"], "final_decision": r["final_decision"],
                "created": r["created"], "declaration": json.loads(r["declaration"]),
                "verdict": json.loads(r["verdict"])}

    def resolve(self, case_id: str, reviewer: str, decision: str, note: str = "") -> None:
        if decision not in ("approve", "reject"):
            raise ValueError("decision must be 'approve' or 'reject'")
        if not reviewer.strip():
            raise ValueError("reviewer is required")
        c = self.get(case_id)
        if c is None:
            raise KeyError(case_id)
        if c["status"] != "pending":
            raise ValueError(f"case {case_id} is not pending")
        with self.db:
            self.db.execute("UPDATE cases SET status='resolved', final_decision=? WHERE case_id=?",
                            (decision, case_id))
            self._log(case_id, "resolved", reviewer.strip(), {"decision": decision, "note": note})
