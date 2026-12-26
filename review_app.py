"""Verification web UI (stdlib only, no JavaScript).

    python review_app.py [--db audit.db] [--port 8000] [--demo] [--extractor gemini|claude|none]

Pages:  Queue (cases awaiting a human)  ·  New check (upload documents, the model fills in the fields,
the rules decide)  ·  Rules (the active configuration)  ·  Audit log (hash-chained history).
Every case has a downloadable Markdown report.

Binds to localhost. No authentication: local demo only; put real auth in front before any shared use.
Use synthetic documents only (see samples/). Uploaded images are sent to the extraction provider,
are held in memory just until the check is submitted, and are never written to disk.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import re
import secrets
import threading
import time
from datetime import date, datetime, timezone
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from extractors import ExtractionError, ExtractorUnavailable, make_extractor
from extractors.throttle import ThrottledExtractor
from compare import build_comparison
from models import Declaration, Verdict
from pipeline import extract_documents, failed_extraction_verdict
from registry import Registry
from report import DOC_LABEL, SOURCES, field_rows, report_for_case
from ruleconfig import default_ruleset
from rules import verify
from store import Store

e = html.escape

MAX_BODY = 12 * 1024 * 1024        # whole upload request
MAX_IMAGE = 5 * 1024 * 1024        # one image
PENDING_TTL = 30 * 60              # seconds an uploaded check stays open
PENDING_MAX = 40

CSS = """
:root{--bg:#f6f7fb;--card:#fff;--ink:#14171f;--mute:#667085;--line:#e4e7ee;--brand:#4f46e5;
--ok:#067647;--okbg:#e7f6ee;--bad:#b42318;--badbg:#fdecea;--warn:#a15c07;--warnbg:#fff3df}
@media(prefers-color-scheme:dark){:root{--bg:#0e1118;--card:#171b25;--ink:#eceff6;--mute:#98a2b3;--line:#2a3040;
--brand:#818cf8;--ok:#4ade80;--okbg:#10301f;--bad:#f87171;--badbg:#3a1618;--warn:#fbbf24;--warnbg:#3a2a0c}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.5 Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--brand);text-decoration:none}a:hover{text-decoration:underline}
header{background:var(--card);border-bottom:1px solid var(--line);position:sticky;top:0}
.bar{max-width:1000px;margin:auto;padding:14px 20px;display:flex;align-items:center;gap:28px;flex-wrap:wrap}
.logo{font-weight:700;font-size:17px;display:flex;align-items:center;gap:8px;color:var(--ink)}
.logo i{width:26px;height:26px;border-radius:8px;background:linear-gradient(135deg,var(--brand),#a78bfa);display:inline-block}
nav a{color:var(--mute);font-weight:500;padding:6px 12px;border-radius:8px;margin-right:4px}
nav a.on,nav a:hover{background:var(--bg);color:var(--ink);text-decoration:none}
main{max-width:1000px;margin:26px auto;padding:0 20px}
h1{font-size:24px;margin:0 0 4px}h2{font-size:15px;margin:0 0 12px}.sub{color:var(--mute);margin:0 0 22px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:14px;margin-bottom:22px}
.stat,.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px;
box-shadow:0 1px 2px rgba(16,24,40,.04)}
.stat b{display:block;font-size:28px;line-height:1.2}.stat span{color:var(--mute);font-size:13px}
.card{margin-bottom:18px}.card.flush{padding:0;overflow:auto}
table{border-collapse:collapse;width:100%}th{font-size:12px;text-transform:uppercase;letter-spacing:.04em;
color:var(--mute);text-align:left;padding:11px 16px;background:var(--bg);border-bottom:1px solid var(--line)}
td{padding:12px 16px;border-bottom:1px solid var(--line);vertical-align:top}tr:last-child td{border-bottom:0}
tbody tr:hover td{background:color-mix(in srgb,var(--brand) 5%,transparent)}
.badge{display:inline-block;padding:2px 10px;border-radius:999px;font-size:12px;font-weight:600;white-space:nowrap}
.approve,.pass,.match,.on{background:var(--okbg);color:var(--ok)}.reject,.fail,.differs{background:var(--badbg);color:var(--bad)}
.review,.pending,.soft{background:var(--warnbg);color:var(--warn)}
.closed,.resolved,.hard,.absent,.off{background:var(--bg);color:var(--mute)}
.mute{color:var(--mute)}.why{max-width:460px;color:var(--mute);font-size:14px}
.tabs{display:flex;gap:6px;margin-bottom:16px}.tabs a{padding:6px 14px;border-radius:999px;border:1px solid var(--line);
color:var(--mute);background:var(--card);font-weight:500}.tabs a.on{background:var(--brand);border-color:var(--brand);color:#fff;text-decoration:none}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}@media(max-width:760px){.grid{grid-template-columns:1fr}}
dl{display:grid;grid-template-columns:140px 1fr;gap:8px 12px;margin:0}dt{color:var(--mute)}dd{margin:0;word-break:break-word}
.meter{height:8px;background:var(--line);border-radius:99px;overflow:hidden;margin:8px 0 4px}.meter div{height:100%;background:var(--brand)}
ul.reasons{margin:10px 0 0;padding-left:18px;color:var(--mute)}
form label{display:block;font-weight:600;margin:12px 0 4px;font-size:13px}
input,select{width:100%;padding:9px 11px;border:1px solid var(--line);border-radius:9px;background:var(--bg);color:var(--ink);font:inherit}
input:focus,select:focus{outline:2px solid var(--brand);outline-offset:1px}
.row{display:flex;gap:12px}.row>*{flex:1}
button{margin-top:16px;padding:10px 18px;border:0;border-radius:9px;background:var(--brand);color:#fff;font:600 15px inherit;cursor:pointer}
button:hover{filter:brightness(1.1)}.flash{padding:11px 16px;border-radius:10px;margin-bottom:18px;background:var(--okbg);color:var(--ok);font-weight:500}
.err{background:var(--badbg);color:var(--bad)}.warnbox{padding:11px 16px;border-radius:10px;margin-bottom:18px;background:var(--warnbg);color:var(--warn);font-weight:500}
.empty{padding:36px;text-align:center;color:var(--mute)}
code{font:12px ui-monospace,Consolas,monospace;color:var(--mute)}
.hint{color:var(--mute);font-size:13px;margin-top:4px}.hint b{color:var(--ink);font-weight:600}
.conf{display:inline-block;font-size:12px;font-weight:600;padding:0 8px;border-radius:999px;margin-left:4px}
.conf.ok{background:var(--okbg);color:var(--ok)}.conf.low{background:var(--warnbg);color:var(--warn)}
.thumbs{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px;margin-bottom:18px}
.thumbs figure{margin:0}.thumbs img{width:100%;border:1px solid var(--line);border-radius:10px;background:#fff;display:block}
.thumbs figcaption{color:var(--mute);font-size:13px;margin-top:4px}
input[type=file]{padding:8px}.actions{display:flex;gap:16px;align-items:center;margin:0 0 18px}
"""

FORM_FIELDS = {  # declaration field -> (input type, required)
    "full_name": ("text", True), "dob": ("date", True), "id_number": ("text", True),
    "father_name": ("text", False), "degree": ("text", False), "university": ("text", False),
    "graduation_year": ("number", False), "certificate_no": ("text", False)}


def page(body: str, active: str = "") -> str:
    def tab(href, label, key):
        return f'<a href="{href}"{" class=on" if active == key else ""}>{label}</a>'
    return (f'<!doctype html><html lang=en><meta charset=utf-8>'
            f'<meta name=viewport content="width=device-width,initial-scale=1">'
            f'<title>Document verification · AIHarness</title><style>{CSS}</style>'
            f'<header><div class=bar><a class=logo href="/"><i></i>AIHarness</a><nav>'
            f'{tab("/", "Queue", "queue")}{tab("/new", "New check", "new")}{tab("/rules", "Rules", "rules")}'
            f'{tab("/audit", "Audit log", "audit")}</nav></div></header>'
            f'<main>{body}</main></html>')


def badge(text: str) -> str:
    return f'<span class="badge {e(text.replace(" ", "-"))}">{e(text)}</span>'


def sniff_image(data: bytes):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def parse_multipart(content_type: str, body: bytes) -> dict[str, bytes]:
    msg = BytesParser(policy=policy.HTTP).parsebytes(
        b"Content-Type: " + content_type.encode("latin-1", "replace") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
    out: dict[str, bytes] = {}
    if msg.is_multipart():
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if name:
                out[name] = part.get_payload(decode=True) or b""
    return out


def default_registry() -> Registry:
    r = Registry()
    r.seed(n=50)                     # same synthetic registry the generator draws its people from
    return r


def match_summary(comp: list) -> str:
    if not comp:
        return '<span class=mute>—</span>'
    bad = [x["label"] for x in comp if x["status"] == "mismatch"]
    ok = sum(x["status"] == "match" for x in comp)
    shaky = [x["label"] for x in comp if x["shaky"] and x["status"] != "mismatch"]
    out = f'<span class="badge pass">{ok} match</span> '
    if bad:
        out += f'<span class="badge fail">{len(bad)} differ</span><div class=why>{e(", ".join(bad))}</div>'
    if shaky:
        out += f'<div class=why>unsure read: {e(", ".join(shaky))}</div>'
    return out


def cell(val, conf=None) -> str:
    if val is None:
        return '<span class=mute>—</span>'
    c = f' <span class=mute>({conf:.0%})</span>' if conf is not None else ""
    return f"{e(val)}{c}"


def comparison_table(comp: list) -> str:
    mark = {"match": '<span class="badge pass">✓ match</span>', "mismatch": '<span class="badge fail">✗ differs</span>',
            "unchecked": '<span class="badge closed">not checked</span>'}
    rows = ""
    for x in comp:
        why = f'<div class=why>failed: {e(", ".join(x["failed"]))}</div>' if x["failed"] else ""
        shaky = ' <span class="badge review">low confidence</span>' if x["shaky"] else ""
        rows += (f'<tr><td><b>{e(x["label"])}</b></td><td>{cell(x["declared"])}</td>'
                 f'<td>{cell(x["id"], x["id_conf"])}</td><td>{cell(x["cert"], x["cert_conf"])}</td>'
                 f'<td>{cell(x["registry"])}</td><td>{mark[x["status"]]}{shaky}{why}</td></tr>')
    return (f'<table><thead><tr><th>Field<th>Declared<th>Read from ID<th>Read from certificate<th>Registry<th>Result</tr></thead>'
            f'<tbody>{rows}</tbody></table>')


def make_handler(store: Store, extractor=None, registry=None, cfg=None, unavailable: str = ""):
    registry = registry or default_registry()
    cfg = cfg or default_ruleset()
    th = cfg.thresholds
    def comparison_for(c: dict) -> list:
        """Declared vs read vs registry, from the stored extraction and the rules' own check results."""
        ex = store.get_extraction(c["case_id"])
        if not ex or (ex["id"] is None and ex["cert"] is None):
            return []
        return build_comparison(Declaration.model_validate(c["declaration"]), ex["id"], ex["cert"], registry,
                                Verdict.model_validate(c["verdict"]).checks, th.min_field_conf)

    pending: dict[str, dict] = {}          # uploaded checks awaiting confirmation; images live only here
    lock = threading.Lock()

    def purge():
        now = time.time()
        for t in [t for t, p in pending.items() if now - p["created"] > PENDING_TTL]:
            del pending[t]
        while len(pending) > PENDING_MAX:
            del pending[min(pending, key=lambda t: pending[t]["created"])]

    class H(BaseHTTPRequestHandler):
        # ---------------------------------------------------------------- plumbing
        def _raw(self, data: bytes, ctype: str, code: int = 200, headers: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _send(self, body: str, code: int = 200, active: str = ""):
            self._raw(page(body, active).encode(), "text/html; charset=utf-8", code)

        def _redirect(self, where: str):
            self.send_response(303)
            self.send_header("Location", where)
            self.end_headers()

        def _read_body(self):
            try:
                n = int(self.headers.get("Content-Length", 0))
            except ValueError:
                n = -1
            if n < 0 or n > MAX_BODY:
                return None
            return self.rfile.read(n)

        # ---------------------------------------------------------------- queue / audit / case
        def _queue(self, q: dict):
            view = q.get("view", ["pending"])[0]
            cs = store.counts()
            cases = store.cases("pending" if view == "pending" else None)
            flash = '<div class=flash>Decision recorded.</div>' if "done" in q else ""
            stats = "".join(f'<div class=stat><b>{n}</b><span>{l}</span></div>' for n, l in (
                (cs["pending"], "Awaiting review"), (cs["resolved"], "Resolved by a person"),
                (cs["closed"], "Decided automatically"), (sum(cs.values()), "Total cases")))
            rows = "".join(
                f'<tr><td><a href="/case/{e(c["case_id"])}"><b>{e(c["case_id"])}</b></a></td>'
                f'<td>{e(c["declaration"]["full_name"])}</td>'
                f'<td>{badge(c["verdict"]["decision"])}</td><td>{badge(c["status"])}</td>'
                f'<td>{match_summary(comparison_for(c))}</td><td class=why>{e("; ".join(c["verdict"]["reasons"])[:160])}</td></tr>' for c in cases)
            table = (f'<table><thead><tr><th>Case<th>Applicant<th>Model verdict<th>Status<th>Fields<th>Why</tr></thead>'
                     f'<tbody>{rows}</tbody></table>' if cases else
                     '<div class=empty>Nothing here. Start a <a href="/new">new check</a>, or run '
                     '<code>python review_app.py --demo</code> to load sample cases.</div>')
            tabs = (f'<div class=tabs><a href="/?view=pending"{" class=on" if view == "pending" else ""}>Needs review</a>'
                    f'<a href="/?view=all"{" class=on" if view == "all" else ""}>All cases</a></div>')
            self._send(f'{flash}<h1>Review queue</h1><p class=sub>Cases the harness could not decide on its own.</p>'
                       f'<div class=stats>{stats}</div>{tabs}<div class="card flush">{table}</div>', active="queue")

        def _case(self, case_id: str, err: str = "", code: int = 200, new: bool = False):
            c = store.get(case_id)
            if not c:
                return self._send('<div class=empty>Case not found.</div>', 404)
            v = c["verdict"]
            decl = "".join(f"<dt>{e(k.replace('_', ' '))}</dt><dd>{e(str(x)) if x is not None else '<span class=mute>—</span>'}</dd>"
                           for k, x in c["declaration"].items() if k != "case_id")
            checks = "".join(
                f'<tr><td><code>{e(k["rule_id"])}</code></td><td>{badge("pass" if k["passed"] else "fail")}</td>'
                f'<td>{badge(k["severity"])}</td><td class=why>{e(k["detail"])}</td></tr>' for k in sorted(v["checks"], key=lambda k: k["passed"])) \
                or '<tr><td colspan=4 class=mute>No checks ran (extraction failed).</td></tr>'
            reasons = "".join(f"<li>{e(r)}</li>" for r in v["reasons"])
            if c["status"] == "pending":
                action = ('<h2>Your decision</h2><form method=post action="/resolve">'
                          f'<input type=hidden name=case_id value="{e(c["case_id"])}">'
                          '<label>Reviewer name</label><input name=reviewer required placeholder="e.g. Priya S.">'
                          '<label>Decision</label><select name=decision><option value=approve>Approve<option value=reject>Reject</select>'
                          '<label>Note (optional)</label><input name=note placeholder="Why did you decide this?">'
                          '<button>Record decision</button></form>')
            else:
                action = f'<h2>Outcome</h2><p>{badge(c["status"])} &nbsp; final decision: {badge(str(c["final_decision"]))}</p>'
            alert = f'<div class="flash err">{e(err)}</div>' if err else ""
            alert += '<div class=flash>Check complete. The verdict and the extraction are recorded in the audit log.</div>' if new else ""

            ex = store.get_extraction(case_id)
            meta = ex["meta"] if ex else {}
            prov = " · ".join(x for x in (
                f'read by {e(str(meta["extractor"]))}' if meta.get("extractor") else "",
                f'rules {e(v["config_version"])}' if v.get("config_version") else "") if x)
            comp = comparison_for(c) if ex else []
            read = (f'<div class="card flush">{comparison_table(comp)}</div>') if comp else ""
            self._send(
                f'{alert}<p><a href="/">← Back to queue</a></p><h1>{e(c["case_id"])}</h1>'
                f'<p class=sub>{e(c["declaration"]["full_name"])}'
                f'{" · <span class=mute>" + prov + "</span>" if prov else ""}</p>'
                f'<div class=actions><a href="/report/{e(c["case_id"])}.md">Download report (.md)</a></div>'
                f'<div class=grid>'
                f'<div class=card><h2>Model verdict</h2>{badge(v["decision"])}'
                f'<div class=meter><div style="width:{v["confidence"] * 100:.0f}%"></div></div>'
                f'<span class=mute>confidence {v["confidence"]:.0%}</span><ul class=reasons>{reasons}</ul></div>'
                f'<div class=card>{action}</div></div>'
                f'{"<h2>What matched and what didn&#39;t</h2>" + read if read else ""}'
                f'<div class=card><h2>Declaration</h2><dl>{decl}</dl></div>'
                f'<div class="card flush"><table><thead><tr><th>Rule<th>Result<th>Severity<th>Detail</tr></thead>'
                f'<tbody>{checks}</tbody></table></div>', code, "queue")

        def _audit(self):
            ok = store.verify_chain()
            log = store.audit_log()[::-1]
            rows = "".join(f'<tr><td class=mute>{e(r["ts"].replace("T", " ")[:19])}</td>'
                           f'<td><a href="/case/{e(r["case_id"])}">{e(r["case_id"])}</a></td><td>{badge(r["event"])}</td>'
                           f'<td>{e(r["actor"])}</td><td class=why>{e(r["detail"][:140])}</td></tr>' for r in log)
            banner = (f'<div class=flash>Hash chain intact · {len(log)} events, none altered.</div>' if ok else
                      '<div class="flash err">Hash chain BROKEN · history was altered.</div>')
            self._send(f'<h1>Audit log</h1><p class=sub>Append-only and hash-chained. Newest first.</p>{banner}'
                       f'<div class="card flush"><table><thead><tr><th>Time<th>Case<th>Event<th>Actor<th>Detail</tr></thead>'
                       f'<tbody>{rows}</tbody></table></div>', active="audit")

        def _rules(self):
            rows = "".join(
                f'<tr><td><code>{e(r.id)}</code></td><td class=why>{e(r.description)}</td>'
                f'<td>{badge(r.severity)}</td><td>{badge("on" if r.enabled else "off")}</td></tr>' for r in cfg.rules)
            tvals = "".join(f"<dt>{e(k)}</dt><dd>{e(str(x))}</dd>" for k, x in th.model_dump().items())
            self._send(f'<h1>Rules</h1><p class=sub>Active configuration <code>{e(cfg.config_version)}</code>. '
                       f'Edit <code>rules.yaml</code> and restart to change it; every verdict records which version made it.</p>'
                       f'<div class=card><h2>Thresholds</h2><dl>{tvals}</dl></div>'
                       f'<div class="card flush"><table><thead><tr><th>Rule<th>What it checks<th>Severity<th>Status</tr></thead>'
                       f'<tbody>{rows}</tbody></table></div>', active="rules")

        # ---------------------------------------------------------------- new check
        def _new(self, err: str = "", code: int = 200):
            alert = f'<div class="flash err">{e(err)}</div>' if err else ""
            if extractor is None:
                body = ('<div class=card><h2>Extraction is not configured</h2>'
                        f'<p>{e(unavailable) or "No extractor was started."}</p>'
                        '<p class=mute>Set <code>GEMINI_API_KEY</code> in your environment or a <code>.env</code> file, '
                        'then restart with <code>python review_app.py</code>. The queue, rules and audit log work without it.</p></div>')
            else:
                body = (f'<div class=card><form method=post action="/extract" enctype="multipart/form-data">'
                        f'<label>ID document (PNG or JPEG)</label><input type=file name=id_image accept="image/png,image/jpeg">'
                        f'<label>Degree certificate (PNG or JPEG)</label><input type=file name=cert_image accept="image/png,image/jpeg">'
                        f'<p class=hint>Upload one or both. <b>{e(extractor.name)}</b> reads the fields, you confirm them, then the rules decide.</p>'
                        f'<button>Read documents</button></form></div>'
                        f'<p class=hint>Demo only: use the synthetic documents in <code>samples/</code>, never real identity documents. '
                        f'Images are sent to the model provider to be read, held in memory until you submit, and never saved to disk. '
                        f'Only a SHA-256 fingerprint goes in the audit log.</p>')
            self._send(f'{alert}<h1>New check</h1><p class=sub>Upload documents and let the model fill in the form.</p>{body}',
                       code, "new")

        def _extract_post(self):
            if extractor is None:
                return self._new("Extraction is not configured.", 400)
            raw = self._read_body()
            if raw is None:
                return self._new("Upload too large (limit 12 MB in total).", 413)
            files = parse_multipart(self.headers.get("Content-Type", ""), raw)
            imgs, err = {}, ""
            for key, label in (("id_image", "ID"), ("cert_image", "certificate")):
                data = files.get(key, b"")
                if not data:
                    continue
                if len(data) > MAX_IMAGE:
                    err = f"The {label} image is larger than 5 MB."
                elif sniff_image(data) is None:
                    err = f"The {label} file is not a PNG or JPEG image."
                else:
                    imgs[key] = data
            if err or not imgs:
                return self._new(err or "Choose at least one document to upload.", 400)
            id_img, cert_img = imgs.get("id_image"), imgs.get("cert_image")
            id_type = sniff_image(id_img) if id_img else "image/png"
            cert_type = sniff_image(cert_img) if cert_img else "image/png"
            id_ex = cert_ex = None
            error = ""
            try:
                id_ex, cert_ex = extract_documents(id_img, cert_img, extractor, id_type, cert_type)
            except ExtractionError as ex:
                error = str(ex)
            meta = {"extractor": extractor.name, "prompt_version": extractor.prompt_version,
                    "id_sha256": hashlib.sha256(id_img).hexdigest() if id_img else None,
                    "cert_sha256": hashlib.sha256(cert_img).hexdigest() if cert_img else None}
            token = secrets.token_urlsafe(12)
            with lock:
                purge()
                pending[token] = {"id_img": id_img, "id_type": id_type, "cert_img": cert_img, "cert_type": cert_type,
                                  "id_ex": id_ex, "cert_ex": cert_ex, "error": error, "meta": meta, "created": time.time()}
            self._confirm(token)

        def _confirm(self, token: str, err: str = "", values: dict | None = None, code: int = 200):
            with lock:
                p = pending.get(token)
            if p is None:
                return self._new("That check has expired. Upload the documents again.", 400)
            warn = ""
            if p["error"]:
                warn = (f'<div class=warnbox>The model could not read these documents ({e(p["error"][:300])}). '
                        'You can still enter the details; the case will go to a human reviewer.</div>')
            thumbs = "".join(
                f'<figure><img src="/img/{e(token)}/{k}" alt="{label} upload"><figcaption>{label}</figcaption></figure>'
                for k, label, present in (("id", "ID document", p["id_img"]), ("cert", "Degree certificate", p["cert_img"])) if present)
            fields = []
            for dfield, label, sources in SOURCES:
                itype, required = FORM_FIELDS[dfield]
                reads = []
                for doc, ef in sources:
                    ex = p["id_ex"] if doc == "id" else p["cert_ex"]
                    f = getattr(ex, ef) if ex is not None else None
                    if f is not None and f.value is not None:
                        reads.append((DOC_LABEL[doc], str(f.value), f.confidence))
                prefill = values.get(dfield, "") if values is not None else (reads[0][1] if reads else "")
                hints = [f'{e(dl)}: <b>{e(v)}</b><span class="conf {"ok" if cf >= th.min_field_conf else "low"}">{cf:.0%}'
                         f'{"" if cf >= th.min_field_conf else " · check this"}</span>' for dl, v, cf in reads]
                if len({v for _, v, _ in reads}) > 1:
                    hints.append('<span class="conf low">the documents disagree</span>')
                if not reads and (p["id_ex"] is not None or p["cert_ex"] is not None):
                    hints.append("not found on the submitted documents")
                step = ' step=1' if itype == "number" else ""
                fields.append(
                    f'<label>{e(label)}{" *" if required else ""}</label>'
                    f'<input type={itype}{step} name={dfield} value="{e(prefill)}"{" required" if required else ""}>'
                    f'<div class=hint>{" · ".join(hints) if hints else "enter it if the applicant declares it"}</div>')
            alert = f'<div class="flash err">{e(err)}</div>' if err else ""
            meta = p["meta"]
            self._send(
                f'{alert}<h1>Confirm the details</h1>'
                f'<p class=sub>Read by {e(meta["extractor"])} · prompt <code>{e(meta["prompt_version"])}</code></p>{warn}'
                f'<div class=thumbs>{thumbs}</div><div class=card><form method=post action="/submit">'
                f'<input type=hidden name=token value="{e(token)}">{"".join(fields)}'
                f'<p class=hint>These values become the applicant\'s declaration. Correct anything the model misread; '
                f'any difference between what you enter and what the document shows is checked by the rules.</p>'
                f'<button>Run checks</button></form></div>', code, "new")

        def _submit_post(self):
            raw = self._read_body()
            if raw is None:
                return self._new("Request too large.", 413)
            f = {k: v[0].strip() for k, v in parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True).items()}
            token = f.get("token", "")
            with lock:
                p = pending.get(token)
            if p is None:
                return self._new("That check has expired. Upload the documents again.", 400)
            case_id = f"web-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
            try:
                decl = Declaration(
                    case_id=case_id, full_name=f.get("full_name", ""), dob=date.fromisoformat(f.get("dob", "")),
                    id_number=f.get("id_number", ""), father_name=f.get("father_name") or None,
                    degree=f.get("degree") or None, university=f.get("university") or None,
                    graduation_year=int(f["graduation_year"]) if f.get("graduation_year") else None,
                    certificate_no=f.get("certificate_no") or None)
                if not decl.full_name or not decl.id_number:
                    raise ValueError("name and ID number are required")
            except ValueError as ex:
                return self._confirm(token, f"Please check the form: {ex}", values=f, code=400)
            if p["error"]:
                verdict = failed_extraction_verdict(case_id, p["error"], cfg)
            else:
                verdict = verify(decl, p["id_ex"], p["cert_ex"], registry, cfg)
            store.record_extraction(case_id, p["id_ex"], p["cert_ex"], {**p["meta"], **({"error": p["error"]} if p["error"] else {})})
            store.record(decl, verdict)
            with lock:
                pending.pop(token, None)          # the images are discarded here
            self._redirect(f"/case/{case_id}?new=1")

        # ---------------------------------------------------------------- routing
        def do_GET(self):
            u = urlsplit(self.path)
            q = parse_qs(u.query)
            if u.path == "/":
                self._queue(q)
            elif u.path.startswith("/case/"):
                self._case(unquote(u.path[6:]), new="new" in q)
            elif u.path == "/new":
                self._new()
            elif u.path == "/rules":
                self._rules()
            elif u.path == "/audit":
                self._audit()
            elif u.path.startswith("/img/"):
                parts = u.path.split("/")
                with lock:
                    p = pending.get(parts[2]) if len(parts) == 4 else None
                img = p and p.get("id_img" if parts[3] == "id" else "cert_img")
                if not img:
                    return self._send('<div class=empty>Not found.</div>', 404)
                self._raw(img, p["id_type" if parts[3] == "id" else "cert_type"], headers={"Cache-Control": "no-store"})
            elif u.path.startswith("/report/") and u.path.endswith(".md"):
                case_id = unquote(u.path[8:-3])
                md = report_for_case(store, case_id) if re.fullmatch(r"[A-Za-z0-9._-]+", case_id) else None
                if md is None:
                    return self._send('<div class=empty>Report not found.</div>', 404)
                self._raw(md.encode(), "text/markdown; charset=utf-8",
                          headers={"Content-Disposition": f'attachment; filename="report-{case_id}.md"'})
            else:
                self._send('<div class=empty>Not found.</div>', 404)

        def do_POST(self):
            if self.path == "/extract":
                return self._extract_post()
            if self.path == "/submit":
                return self._submit_post()
            if self.path != "/resolve":
                return self._send('<div class=empty>Not found.</div>', 404)
            raw = self._read_body() or b""
            f = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
            try:
                store.resolve(f.get("case_id", ""), f.get("reviewer", ""), f.get("decision", ""), f.get("note", ""))
            except (ValueError, KeyError) as ex:
                return self._case(f.get("case_id", ""), str(ex), 400)
            self._redirect("/?done=1")

        def log_message(self, *a):
            pass
    return H


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="audit.db")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--demo", action="store_true", help="fill the db with synthetic cases first")
    ap.add_argument("--extractor", default="gemini", choices=["gemini", "claude", "none"],
                    help="model that reads uploaded documents on the New check page (default: gemini)")
    a = ap.parse_args()
    store = Store(a.db)
    if a.demo:
        from demo import seed_demo
        print(f"seeded {seed_demo(store)} demo cases")
    extractor, why = None, ""
    if a.extractor != "none":
        try:
            # a busy model (503) or a free-tier quota hit (429) is retried a few times before a human is asked
            extractor = ThrottledExtractor(make_extractor(a.extractor), retries=3, backoff=4.0)
            print(f"extractor: {extractor.name}")
        except ExtractorUnavailable as ex:
            why = str(ex)
            print(f"note: {why}\n      The queue works; 'New check' needs a key.")
    print(f"rules: {default_ruleset().config_version}\nhttp://127.0.0.1:{a.port}")
    ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(store, extractor, unavailable=why)).serve_forever()
