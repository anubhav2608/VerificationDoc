"""Minimal review-queue web UI (stdlib only).   python review_app.py [--db audit.db] [--port 8000]

Binds to localhost. No authentication: local demo only; put real auth in front before any shared use.
"""
from __future__ import annotations

import argparse
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote

from store import Store

e = html.escape
PAGE = """<!doctype html><meta charset=utf-8><title>Review queue</title>
<style>body{{font:15px system-ui;max-width:860px;margin:2rem auto;padding:0 1rem}}
table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #ccc;padding:6px;text-align:left}}
.bad{{color:#b00020}}.ok{{color:#0a7a2f}}</style>
<nav><a href="/">Queue</a> · <a href="/audit">Audit log</a></nav>{body}"""


def make_handler(store: Store):
    class H(BaseHTTPRequestHandler):
        def _send(self, body: str, code: int = 200):
            data = PAGE.format(body=body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            p = self.path.split("?")[0]
            if p == "/":
                rows = "".join(
                    f'<tr><td><a href="/case/{e(c["case_id"])}">{e(c["case_id"])}</a></td>'
                    f'<td>{e(c["declaration"]["full_name"])}</td><td>{e("; ".join(c["verdict"]["reasons"]))}</td></tr>'
                    for c in store.pending())
                self._send(f"<h1>Pending review ({len(store.pending())})</h1>"
                           f"<table><tr><th>Case</th><th>Applicant</th><th>Why</th></tr>{rows}</table>")
            elif p.startswith("/case/"):
                c = store.get(unquote(p[6:]))
                if not c:
                    return self._send("<p>Not found</p>", 404)
                checks = "".join(
                    f'<tr><td>{e(k["rule_id"])}</td><td class="{"ok" if k["passed"] else "bad"}">'
                    f'{"pass" if k["passed"] else "FAIL"}</td><td>{e(k["severity"])}</td><td>{e(k["detail"])}</td></tr>'
                    for k in c["verdict"]["checks"])
                decl = "".join(f"<tr><td>{e(k)}</td><td>{e(str(v))}</td></tr>" for k, v in c["declaration"].items())
                form = ""
                if c["status"] == "pending":
                    form = ('<h2>Decision</h2><form method=post action="/resolve">'
                            f'<input type=hidden name=case_id value="{e(c["case_id"])}">'
                            'Reviewer <input name=reviewer required> '
                            '<select name=decision><option>approve<option>reject</select><br>'
                            'Note <input name=note size=50> <button>Submit</button></form>')
                else:
                    form = f'<p>Status: {e(c["status"])} → {e(str(c["final_decision"]))}</p>'
                self._send(f'<h1>{e(c["case_id"])}</h1><p>Model verdict: <b>{e(c["verdict"]["decision"])}</b> '
                           f'(confidence {c["verdict"]["confidence"]:.2f})</p><h2>Declaration</h2><table>{decl}</table>'
                           f'<h2>Checks</h2><table>{checks}</table>{form}')
            elif p == "/audit":
                rows = "".join(f'<tr><td>{e(r["ts"])}</td><td>{e(r["case_id"])}</td><td>{e(r["event"])}</td>'
                               f'<td>{e(r["actor"])}</td><td>{e(r["detail"])}</td></tr>' for r in store.audit_log())
                ok = store.verify_chain()
                self._send(f'<h1>Audit log</h1><p class="{"ok" if ok else "bad"}">Hash chain: '
                           f'{"intact" if ok else "BROKEN - history was altered"}</p>'
                           f'<table><tr><th>Time</th><th>Case</th><th>Event</th><th>Actor</th><th>Detail</th></tr>{rows}</table>')
            else:
                self._send("<p>Not found</p>", 404)

        def do_POST(self):
            if self.path != "/resolve":
                return self._send("<p>Not found</p>", 404)
            n = int(self.headers.get("Content-Length", 0))
            f = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}
            try:
                store.resolve(f.get("case_id", ""), f.get("reviewer", ""), f.get("decision", ""), f.get("note", ""))
            except (ValueError, KeyError) as ex:
                return self._send(f'<p class="bad">{e(str(ex))}</p>', 400)
            self.send_response(303)
            self.send_header("Location", "/")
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
