"""Offline tests for the upload -> extract -> confirm -> verdict -> report flow (real local server, stand-in extractor)."""
from __future__ import annotations

import re
import random
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

from extractors import ExtractionError, LabelExtractor
from generator import build_case, sample_people
from models import CertificateExtraction, IDExtraction
from registry import Registry
from review_app import make_handler, parse_multipart
from store import Store

REG = Registry()
REG.seed(n=50)
BOUNDARY = "----aiharnessboundary"


def case(scenario: str, cid: str = "c"):
    return build_case(sample_people(REG)[0], REG, random.Random(1), scenario, cid)


class serve:
    """Context manager: a real server on a free port."""
    def __init__(self, store, **kw):
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store, registry=REG, **kw))

    def __enter__(self):
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self.srv.server_port}"

    def __exit__(self, *a):
        self.srv.shutdown()


def http(url, data=None, headers=None):
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers or {}))
        return r.status, r.headers, r.read(), r.geturl()
    except urllib.error.HTTPError as ex:
        return ex.code, ex.headers, ex.read(), url


def multipart(files: dict[str, tuple[str, bytes]]):
    out = b""
    for name, (fn, data) in files.items():
        out += (f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="{name}"; filename="{fn}"\r\n'
                f'Content-Type: application/octet-stream\r\n\r\n').encode() + data + b"\r\n"
    return out + f"--{BOUNDARY}--\r\n".encode(), {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}


def upload(base, c, only=None):
    files = {"id_image": ("id.png", c["id_png"]), "cert_image": ("cert.png", c["cert_png"])}
    body, headers = multipart({k: v for k, v in files.items() if only in (None, k)})
    return http(base + "/extract", body, headers)


def token_of(page: bytes) -> str:
    return re.search(r'name=token value="([^"]+)"', page.decode()).group(1)


def form_values(c) -> dict:
    d = c["label"]["declaration"]
    return {k: ("" if d.get(k) is None else str(d[k])) for k in
            ("full_name", "dob", "id_number", "father_name", "degree", "university", "graduation_year", "certificate_no")}


def submit(base, token, values):
    return http(base + "/submit", urllib.parse.urlencode({"token": token, **values}).encode())


def run_flow(scenario, extractor=None, edit=None):
    """Upload, confirm with the prefilled values (optionally edited), return (store, case_id, final page)."""
    c = case(scenario)
    store = Store(":memory:")
    ex = extractor or LabelExtractor.from_label(c["label"])
    with serve(store, extractor=ex) as base:
        code, _, page, _ = upload(base, c)
        assert code == 200, page
        v = {**form_values(c), **(edit or {})}
        code, _, final, url = submit(base, token_of(page), v)
    cid = urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1]
    return store, cid, final.decode()


# ---------------------------------------------------------------- pages
def test_new_page_explains_how_to_enable_extraction_when_there_is_no_key():
    with serve(Store(":memory:"), extractor=None, unavailable="No Gemini API key found.") as base:
        code, _, body, _ = http(base + "/new")
    page = body.decode()
    assert code == 200 and "No Gemini API key found." in page and "GEMINI_API_KEY" in page
    assert "name=id_image" not in page and "<form" not in page          # no upload form without an extractor


def test_upload_reads_the_documents_and_prefills_the_form():
    c = case("genuine")
    ex = LabelExtractor.from_label(c["label"])
    with serve(Store(":memory:"), extractor=ex) as base:
        code, _, body, _ = upload(base, c)
        page = body.decode()
        token = token_of(body)
        assert code == 200 and "Confirm the details" in page
        assert f'name=full_name value="{c["label"]["declaration"]["full_name"]}"' in page
        assert f'name=id_number value="{c["label"]["declaration"]["id_number"]}"' in page
        assert "95%" in page and ex.name in page
        code, hdr, img, _ = http(f"{base}/img/{token}/id")
        assert code == 200 and hdr["Content-Type"] == "image/png" and img == c["id_png"]


def test_low_confidence_fields_are_flagged_on_the_form():
    c = case("genuine_degraded")                   # LabelExtractor reads degraded scans at 0.6
    with serve(Store(":memory:"), extractor=LabelExtractor.from_label(c["label"])) as base:
        _, _, body, _ = upload(base, c)
    assert "check this" in body.decode()


# ---------------------------------------------------------------- full flow
def test_genuine_documents_are_approved_and_everything_is_recorded():
    store, cid, final = run_flow("genuine")
    c = store.get(cid)
    assert c["verdict"]["decision"] == "approve" and c["status"] == "closed"
    assert "Check complete" in final and "Download report" in final
    assert [r["event"] for r in store.audit_log(cid)] == ["extracted", "verdict"]
    meta = store.get_extraction(cid)["meta"]
    assert len(meta["id_sha256"]) == 64 and len(meta["cert_sha256"]) == 64          # fingerprints, not images
    assert c["verdict"]["config_version"].startswith("default@v1+") and store.verify_chain()


def test_tampered_document_is_rejected_by_the_rules_not_the_model():
    store, cid, _ = run_flow("tampered_dob")
    c = store.get(cid)
    assert c["verdict"]["decision"] == "reject"
    assert any(k["rule_id"] == "registry.identity_dob" and not k["passed"] for k in c["verdict"]["checks"])


def test_a_correction_that_differs_from_the_document_is_checked():
    store, cid, _ = run_flow("genuine", edit={"full_name": "Someone Else"})
    c = store.get(cid)
    failed = {k["rule_id"] for k in c["verdict"]["checks"] if not k["passed"]}
    assert c["verdict"]["decision"] == "reject" and "decl.name" in failed


def test_shaky_reads_go_to_the_review_queue():
    store, cid, _ = run_flow("genuine_degraded")
    c = store.get(cid)
    assert c["verdict"]["decision"] == "review" and c["status"] == "pending"
    assert [x["case_id"] for x in store.pending()] == [cid]


class _Broken:
    name, prompt_version = "broken-model", "v0"

    def extract_id(self, image, media_type="image/png"):
        raise ExtractionError("model returned garbage")

    extract_certificate = extract_id


def test_extraction_failure_still_lets_a_human_take_over():
    c = case("genuine")
    store = Store(":memory:")
    with serve(store, extractor=_Broken()) as base:
        _, _, page, _ = upload(base, c)
        assert "could not read these documents" in page.decode()
        _, _, final, url = submit(base, token_of(page), form_values(c))
    cid = urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1]
    got = store.get(cid)
    assert got["verdict"]["decision"] == "review" and got["status"] == "pending"
    assert "extraction failed" in got["verdict"]["reasons"][0]
    assert "model returned garbage" in store.audit_log(cid)[0]["detail"]


# ---------------------------------------------------------------- report
def test_report_downloads_as_markdown_and_updates_after_human_review():
    store, cid, _ = run_flow("genuine_degraded")
    with serve(store, extractor=None) as base:
        code, hdr, body, _ = http(f"{base}/report/{cid}.md")
        md = body.decode()
        assert code == 200 and hdr["Content-Type"].startswith("text/markdown")
        assert f'filename="report-{cid}.md"' in hdr["Content-Disposition"]
        assert md.startswith(f"# Verification report: {cid}") and "REVIEW" in md and "Awaiting human review" in md
        assert "## Declared vs read from the documents" in md and "## Audit trail" in md
        store.resolve(cid, "priya", "approve", "looked fine")
        md2 = http(f"{base}/report/{cid}.md")[2].decode()
    assert "Final decision (human review)" in md2 and "priya" in md2 and "looked fine" in md2


def test_report_endpoint_is_not_a_file_reader():
    store = Store(":memory:")
    with serve(store, extractor=None) as base:
        for path in ("/report/nope.md", "/report/..%2f..%2fetc%2fpasswd.md", "/report/a%0d%0ab.md"):
            assert http(base + path)[0] == 404


# ---------------------------------------------------------------- bad input and safety
def test_uploads_that_are_not_images_are_refused():
    c = case("genuine")
    with serve(Store(":memory:"), extractor=LabelExtractor.from_label(c["label"])) as base:
        body, h = multipart({"id_image": ("evil.png", b"<script>alert(1)</script>")})
        code, _, page, _ = http(base + "/extract", body, h)
        assert code == 400 and "not a PNG or JPEG" in page.decode()
        body, h = multipart({})
        code, _, page, _ = http(base + "/extract", body, h)
        assert code == 400 and "at least one document" in page.decode()


def test_unknown_or_expired_token_is_refused():
    with serve(Store(":memory:"), extractor=None) as base:
        code, _, page, _ = submit(base, "bogus", {"full_name": "A B", "dob": "2000-01-01", "id_number": "1" * 12})
        assert code == 400 and "expired" in page.decode()
        assert http(base + "/img/bogus/id")[0] == 404


def test_invalid_form_values_are_reported_without_losing_the_upload():
    c = case("genuine")
    store = Store(":memory:")
    with serve(store, extractor=LabelExtractor.from_label(c["label"])) as base:
        _, _, page, _ = upload(base, c)
        token = token_of(page)
        code, _, again, _ = submit(base, token, {**form_values(c), "dob": "31/02/1990"})
        assert code == 400 and "Please check the form" in again.decode()
        code, *_ = submit(base, token, form_values(c))          # same token still works
        assert code == 200 and len(store.cases()) == 1


class _Hostile:
    name, prompt_version = "hostile", "v0"

    def extract_id(self, image, media_type="image/png"):
        f = lambda v: {"value": v, "confidence": 0.99}
        return IDExtraction.model_validate({"full_name": f("<script>alert(1)</script>"), "dob": f("1990-01-01"),
                                            "id_number": f('"><img src=x onerror=alert(2)>'), "father_name": f(None)})

    def extract_certificate(self, image, media_type="image/png"):
        raise AssertionError("not used")


def test_text_the_model_read_off_a_document_cannot_inject_html():
    c = case("genuine")
    with serve(Store(":memory:"), extractor=_Hostile()) as base:
        _, _, body, _ = upload(base, c, only="id_image")
    page = body.decode()
    assert "<script>alert" not in page and "<img src=x" not in page
    assert "&lt;script&gt;" in page


def test_rules_page_shows_the_active_configuration():
    with serve(Store(":memory:"), extractor=None) as base:
        page = http(base + "/rules")[2].decode()
    assert "default@v1+" in page and "id.checksum" in page and "name_match" in page


def test_multipart_parser_preserves_binary_bytes_exactly():
    c = case("genuine")
    body, h = multipart({"id_image": ("id.png", c["id_png"]), "cert_image": ("c.png", c["cert_png"])})
    got = parse_multipart(h["Content-Type"], body)
    assert got["id_image"] == c["id_png"] and got["cert_image"] == c["cert_png"]


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failures = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except AssertionError as e:
            failures += 1
            print(f"FAIL  {name}: {str(e)[:300]}")
    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    raise SystemExit(1 if failures else 0)
