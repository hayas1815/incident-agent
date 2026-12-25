"""Local browser UI server for reviewing proposed incident remediation.

The server is read-only except for writing a separate approval.json decision
record. It never applies remediation to source code, data, or infrastructure.
"""

from __future__ import annotations

import html
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "outputs/runs"


def _escape(value: object) -> str:
    return html.escape(str(value))


def _page() -> str:
    cards: list[str] = []
    for path in sorted(RUNS.glob("*/package.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        inc = data["incident"]
        diag = data["diagnosis"]
        rec = data.get("recommendation")
        sid = _escape(inc["id"])
        title = _escape(inc["title"])
        domain = _escape(inc["failure_domain"])
        rc = _escape(diag.get("root_cause") or "Not verified")
        if rec:
            risks = "".join(f"<li>{_escape(risk)}</li>" for risk in rec["risks"])
            rec_html = f"""
            <div class="recommend"><b>Proposed change — NOT APPLIED</b>
              <p>{_escape(rec['proposed_change'])}</p>
              <b>Risks</b><ul>{risks}</ul>
              <b>Validation</b><p>{_escape(rec['validation_plan'])}</p>
              <b>Rollback</b><p>{_escape(rec['rollback'])}</p>
              <b>Evidence</b><p>{_escape(', '.join(rec['evidence_ids']))}</p>
            </div>"""
        else:
            rec_html = "<div class='recommend none'><b>No recommendation</b><p>False alarm or root cause remains unverified.</p></div>"
        approval = ""
        approval_path = path.with_name("approval.json")
        if approval_path.is_file():
            try:
                ar = json.loads(approval_path.read_text(encoding="utf-8"))
                approval = f"<div class='approval'><b>Review record</b><p>{_escape(ar.get('decision'))} by {_escape(ar.get('reviewer'))}</p><p>{_escape(ar.get('notes') or '')}</p></div>"
            except Exception:
                approval = "<div class='approval'><b>Review record</b><p>Unreadable approval.json</p></div>"
        cards.append(f"""
        <article><h2>{sid}</h2><p class="title">{title}</p>
        <div class="grid"><div><b>Failure domain</b><p>{domain}</p></div>
        <div><b>Root cause</b><p>{rc}</p></div></div>{rec_html}
        <div class="gate">Approval gate: <b>PENDING</b> - no change applied</div>{approval}
        <details><summary>Human review</summary>
          <form method="POST" action="/review">
            <input type="hidden" name="package" value="{_escape(str(path))}">
            <label>Reviewer <input name="reviewer" required></label>
            <label>Notes <input name="notes"></label>
            <label>Decision
              <select name="decision"><option>approve</option><option>reject</option><option>request_more_investigation</option></select>
            </label>
            <button type="submit">Record decision</button>
          </form>
        </details></article>""")
    body = "\n".join(cards) or '<p>No packages yet. Run <code>python -m agent.level2_cli run &lt;bundle&gt;</code>.</p>'
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Incident Agent — Level 2 Review</title>
    <style>body{{font-family:system-ui,Arial;margin:0;background:#f5f7fb;color:#172033}}header{{background:#1b2544;color:white;padding:24px 32px}}main{{max-width:1100px;margin:auto;padding:24px}}article{{background:white;border:1px solid #dde3ee;border-radius:12px;padding:18px;margin:16px 0;box-shadow:0 2px 10px #00000008}}h2{{margin:0 0 4px}}.title{{color:#667085}}.grid{{display:grid;grid-template-columns:1fr 2fr;gap:16px}}.recommend{{background:#f6f8fc;border-radius:8px;padding:12px;margin-top:10px}}.recommend.none{{background:#fff7ed}}.gate{{background:#eef6ff;border-left:4px solid #3b82f6;padding:10px;margin:12px 0}}form{{display:grid;grid-template-columns:repeat(2,minmax(160px,1fr));gap:10px}}label{{display:grid;gap:4px}}button{{background:#1b2544;color:white;border:0;border-radius:6px;padding:10px}}code{{background:#eef2f7;padding:2px 5px}}</style></head>
    <body><header><h1>Incident Agent · Level 2 Review</h1><p>Evidence-grounded proposals — nothing is applied automatically</p></header>
    <main>{body}</main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            body = b'{"status":"ok","mode":"review_only","mutation_enabled":false}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path.startswith("/explain/"):
            sid = parsed.path.split("/", 2)[-1]
            path = RUNS / sid / "package.json"
            if not path.is_file():
                self.send_error(404)
                return
            data = json.loads(path.read_text(encoding="utf-8"))
            body = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path != "/":
            self.send_error(404)
            return
        body = _page().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if urlparse(self.path).path != "/review":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        form = parse_qs(self.rfile.read(length).decode("utf-8"))
        from agent.approval import apply_review
        try:
            apply_review(form["package"][0], decision=form["decision"][0], reviewer=form["reviewer"][0], notes=form.get("notes", [""])[0])
            body = b'<h1>Decision recorded</h1><p>No remediation was applied. <a href="/">Back</a></p>'
            self.send_response(200)
        except Exception as exc:
            body = (f"<h1>Review rejected</h1><p>{_escape(exc)}</p><a href='/'>Back</a>").encode("utf-8")
            self.send_response(400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 8787), Handler)
    print("Level 2 UI: http://127.0.0.1:8787")
    print("Stop with Ctrl+C — no incident changes are applied.")
    server.serve_forever()


if __name__ == "__main__":
    raise SystemExit(main())
