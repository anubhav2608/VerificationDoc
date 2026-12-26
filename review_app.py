"""Review-queue web UI (stdlib only, no JavaScript).   python review_app.py [--db audit.db] [--port 8000] [--demo]

Binds to localhost. No authentication: local demo only; put real auth in front before any shared use.
"""
from __future__ import annotations

import argparse
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from store import Store

e = html.escape

CSS = """
:root{--bg:#f6f7fb;--card:#fff;--ink:#14171f;--mute:#667085;--line:#e4e7ee;--brand:#4f46e5;
--ok:#067647;--okbg:#e7f6ee;--bad:#b42318;--badbg:#fdecea;--warn:#a15c07;--warnbg:#fff3df}
@media(prefers-color-scheme:dark){:root{--bg:#0e1118;--card:#171b25;--ink:#eceff6;--mute:#98a2b3;--line:#2a3040;
--brand:#818cf8;--ok:#4ade80;--okbg:#10301f;--bad:#f87171;--badbg:#3a1618;--warn:#fbbf24;--warnbg:#3a2a0c}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.5 Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--brand);text-decoration:none}a:hover{text-decoration:underline}
header{background:var(--card);border-bottom:1px solid var(--line);position:sticky;top:0}
.bar{max-width:1000px;margin:auto;padding:14px 20px;display:flex;align-items:center;gap:28px}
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
.card{margin-bottom:18px}.card.flush{padding:0;overflow:hidden}
table{border-collapse:collapse;width:100%}th{font-size:12px;text-transform:uppercase;letter-spacing:.04em;
color:var(--mute);text-align:left;padding:11px 16px;background:var(--bg);border-bottom:1px solid var(--line)}
td{padding:12px 16px;border-bottom:1px solid var(--line);vertical-align:top}tr:last-child td{border-bottom:0}
tbody tr:hover td{background:color-mix(in srgb,var(--brand) 5%,transparent)}
.badge{display:inline-block;padding:2px 10px;border-radius:999px;font-size:12px;font-weight:600}
.approve,.pass{background:var(--okbg);color:var(--ok)}.reject,.fail{background:var(--badbg);color:var(--bad)}
.review,.pending,.soft{background:var(--warnbg);color:var(--warn)}.closed,.resolved,.hard{background:var(--bg);color:var(--mute)}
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
.err{background:var(--badbg);color:var(--bad)}.empty{padding:36px;text-align:center;color:var(--mute)}
code{font:12px ui-monospace,Consolas,monospace;color:var(--mute)}
"""


def page(body: str, active: str = "") -> str:
    def tab(href, label, key):
        return f'<a href="{href}"{" class=on" if active == key else ""}>{label}</a>'
    return (f'<!doctype html><html lang=en><meta charset=utf-8>'
            f'<meta name=viewport content="width=device-width,initial-scale=1">'
            f'<title>Document verification · Review</title><style>{CSS}</style>'
            f'<header><div class=bar><a class=logo href="/"><i></i>AIHarness</a><nav>'
            f'{tab("/", "Queue", "queue")}{tab("/audit", "Audit log", "audit")}</nav></div></header>'
            f'<main>{body}</main></html>')


def badge(text: str) -> str:
    return f'<span class="badge {e(text)}">{e(text)}</span>'


def match_summary(comp: list) -> str:
    if not comp:
        return '<span class=mute>—</span>'
    bad = [r["label"] for r in comp if r["status"] == "mismatch"]
    ok = sum(r["status"] == "match" for r in comp)
    shaky = [r["label"] for r in comp if r["shaky"] and r["status"] != "mismatch"]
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
    if not comp:
        return '<div class=empty>No comparison available (extraction failed or older case).</div>'
    mark = {"match": '<span class="badge pass">✓ match</span>', "mismatch": '<span class="badge fail">✗ differs</span>',
            "unchecked": '<span class="badge closed">not checked</span>'}
    rows = ""
    for r in comp:
        why = f'<div class=why>failed: {e(", ".join(r["failed"]))}</div>' if r["failed"] else ""
        shaky = ' <span class="badge review">low confidence</span>' if r["shaky"] else ""
        rows += (f'<tr><td><b>{e(r["label"])}</b></td><td>{cell(r["declared"])}</td>'
                 f'<td>{cell(r["id"], r["id_conf"])}</td><td>{cell(r["cert"], r["cert_conf"])}</td>'
                 f'<td>{cell(r["registry"])}</td><td>{mark[r["status"]]}{shaky}{why}</td></tr>')
    return (f'<table><thead><tr><th>Field<th>Declared<th>Read from ID<th>Read from certificate<th>Registry<th>Result</tr></thead>'
            f'<tbody>{rows}</tbody></table>')


def make_handler(store: Store):
    class H(BaseHTTPRequestHandler):
        def _send(self, body: str, code: int = 200, active: str = ""):
            data = page(body, active).encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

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
                f'<td>{match_summary(c["comparison"])}</td><td class=why>{e("; ".join(c["verdict"]["reasons"])[:160])}</td></tr>' for c in cases)
            table = (f'<table><thead><tr><th>Case<th>Applicant<th>Model verdict<th>Status<th>Fields<th>Why</tr></thead>'
                     f'<tbody>{rows}</tbody></table>' if cases else
                     '<div class=empty>Nothing here. Run <code>python review_app.py --demo</code> to load sample cases.</div>')
            tabs = (f'<div class=tabs><a href="/?view=pending"{" class=on" if view == "pending" else ""}>Needs review</a>'
                    f'<a href="/?view=all"{" class=on" if view == "all" else ""}>All cases</a></div>')
            self._send(f'{flash}<h1>Review queue</h1><p class=sub>Cases the harness could not decide on its own.</p>'
                       f'<div class=stats>{stats}</div>{tabs}<div class="card flush">{table}</div>', active="queue")

        def _case(self, case_id: str, err: str = "", code: int = 200):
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
            self._send(
                f'{alert}<p><a href="/">← Back to queue</a></p><h1>{e(c["case_id"])}</h1>'
                f'<p class=sub>{e(c["declaration"]["full_name"])}</p><div class=grid>'
                f'<div class=card><h2>Model verdict</h2>{badge(v["decision"])}'
                f'<div class=meter><div style="width:{v["confidence"] * 100:.0f}%"></div></div>'
                f'<span class=mute>confidence {v["confidence"]:.0%}</span><ul class=reasons>{reasons}</ul></div>'
                f'<div class=card>{action}</div></div>'
                f'<div class="card flush"><div style="padding:16px 18px 0"><h2>What matched and what didn\'t</h2></div>'
                f'{comparison_table(c["comparison"])}</div>'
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

        def do_GET(self):
            u = urlsplit(self.path)
            if u.path == "/":
                self._queue(parse_qs(u.query))
            elif u.path.startswith("/case/"):
                self._case(unquote(u.path[6:]))
            elif u.path == "/audit":
                self._audit()
            else:
                self._send('<div class=empty>Not found.</div>', 404)

        def do_POST(self):
            if self.path != "/resolve":
                return self._send('<div class=empty>Not found.</div>', 404)
            n = int(self.headers.get("Content-Length", 0))
            f = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}
            try:
                store.resolve(f.get("case_id", ""), f.get("reviewer", ""), f.get("decision", ""), f.get("note", ""))
            except (ValueError, KeyError) as ex:
                return self._case(f.get("case_id", ""), str(ex), 400)
            self.send_response(303)
            self.send_header("Location", "/?done=1")
            self.end_headers()

        def log_message(self, *a):
            pass
    return H


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="audit.db")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--demo", action="store_true", help="fill the db with synthetic cases first")
    a = ap.parse_args()
    if a.demo:
        from demo import seed_demo
        print(f"seeded {seed_demo(Store(a.db))} demo cases")
    print(f"http://127.0.0.1:{a.port}")
    ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(Store(a.db))).serve_forever()
