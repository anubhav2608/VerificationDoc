"""End-to-end flow test: documents -> pipeline -> store -> review -> audit (offline)."""
from __future__ import annotations

from run_flow import run_flow
from store import Store


def test_full_flow_ends_with_a_person_and_an_intact_audit_trail():
    s = Store(":memory:")
    res = run_flow(s, "label", n=9, log=lambda *_: None)
    assert len(res) == 9 and all(r[3] == "ok" for r in res)
    assert not any(r[1] == "approve" and r[0] not in ("genuine", "injection") for r in res)
    pend = s.pending()
    assert pend, "degraded scans should land in the review queue"
    s.resolve(pend[0]["case_id"], "tester", "approve", "looks fine")
    assert s.get(pend[0]["case_id"])["status"] == "resolved"
    assert s.verify_chain()
    assert [e["event"] for e in s.audit_log(pend[0]["case_id"])] == ["extracted", "verdict", "queued", "resolved"]


def test_noisy_flow_never_approves_fraud():
    s = Store(":memory:")
    res = run_flow(s, "noisy", n=27, p=0.25, log=lambda *_: None)
    assert not [r for r in res if r[1] == "approve" and r[0] not in ("genuine", "injection")]
    assert s.verify_chain()


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t(); print("PASS ", t.__name__)
    print(f"{len(tests)}/{len(tests)} passed")
