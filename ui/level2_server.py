"""Local browser UI server for reviewing proposed incident remediation.

The server is read-only except for writing a separate approval.json decision
record. It never applies remediation to source code, data, or infrastructure.
"""

from __future__ import annotations

import hmac
import html
import json
import re
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "outputs/runs"
_MAX_FORM_BYTES = 64 * 1024
_PACKAGE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_CSRF_VALUE = secrets.token_urlsafe(32)
_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'unsafe-inline'; form-action 'self'; "
        "frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def _escape(value: object) -> str:
    return html.escape(str(value))


def _resolve_package_path(package_path: str | Path) -> Path:
    """Return a package.json strictly inside RUNS; reject traversal/unexpected names."""
    candidate = Path(package_path).resolve()
    runs_root = RUNS.resolve()
    if candidate.name != "package.json":
        raise ValueError("package must point to package.json")
    if candidate.parent.parent != runs_root:
        raise ValueError("package is outside the review output directory")
    return candidate


def _resolve_package_id(sid: str) -> Path:
    if not sid or sid in (".", "..") or not _PACKAGE_ID_RE.match(sid):
        raise ValueError("invalid package identifier")
    path = (RUNS / sid / "package.json").resolve()
    runs_root = RUNS.resolve()
    if path.parent.parent != runs_root or not path.is_file():
        raise FileNotFoundError(sid)
    return path


def _review_html(path: Path) -> str:
    approval_path = path.with_name("approval.json")
    if not approval_path.is_file() and not path.with_name("approval_log.jsonl").is_file():
        return ""
    from agent.approval import verify_approval_record

    verification = verify_approval_record(path)
    ar = verification.record or {}
    status = verification.status.upper()
    return (
        "<div class='approval'><b>Review record (separate approval.json; package unchanged)</b>"
        f"<p><b>Integrity:</b> {_escape(status)} — {_escape(verification.reason)}</p>"
        f"<p><b>{_escape(ar.get('decision'))}</b> by {_escape(ar.get('reviewer'))}"
        f" at {_escape(ar.get('decided_at') or 'unknown time')}</p>"
        f"<p>{_escape(ar.get('notes') or 'No notes provided.')}</p>"
        f"<p>Recorded status: {_escape(ar.get('status') or 'PROPOSED_NOT_APPLIED')}</p></div>"
    )


def _page(csrf_value: str | None = None) -> str:
    csrf_value = csrf_value or _CSRF_VALUE
    cards: list[str] = []
    for path in sorted(RUNS.glob("*/package.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cards.append(
                f"<article><h2>{_escape(path.parent.name)}</h2>"
                "<p class='title'>Unreadable package.json</p></article>"
            )
            continue
        inc = data.get("incident") or {}
        diag = data.get("diagnosis") or {}
        rec = data.get("recommendation")
        sid = _escape(inc.get("id", path.parent.name))
        title = _escape(inc.get("title", ""))
        domain = _escape(inc.get("failure_domain", "unknown"))
        rc = _escape(diag.get("root_cause") or "Not verified")
        summary = _escape(diag.get("summary") or "No summary available.")
        conf = diag.get("confidence") or {}
        conf_text = _escape(f"{conf.get('level', 'unknown')} ({conf.get('score', '?')})")
        missing = diag.get("missing_evidence") or []
        missing_html = "".join(f"<li>{_escape(item)}</li>" for item in missing)
        if rec:
            risks = "".join(f"<li>{_escape(risk)}</li>" for risk in rec.get("risks", []))
            impacted = ", ".join(rec.get("impacted_components") or [])
            rec_html = f"""
            <div class="recommend"><b>Proposed change — {_escape(rec.get('status', 'PROPOSED_NOT_APPLIED'))}</b>
              <p>{_escape(rec.get('proposed_change', ''))}</p>
              <p><b>Action type:</b> {_escape(rec.get('action_type', 'unknown'))} ·
                 <b>Target:</b> {_escape(rec.get('target', 'unknown'))}</p>
              <p><b>Rationale:</b> {_escape(rec.get('rationale', ''))}</p>
              <b>Impacted components</b><p>{_escape(impacted or 'not listed')}</p>
              <b>Risks</b><ul>{risks}</ul>
              <b>Validation</b><p>{_escape(rec.get('validation_plan', ''))}</p>
              <b>Rollback</b><p>{_escape(rec.get('rollback', ''))}</p>
              <b>Evidence</b><p>{_escape(', '.join(rec.get('evidence_ids') or []))}</p>
            </div>"""
        else:
            rec_html = "<div class='recommend none'><b>No recommendation</b><p>False alarm or root cause remains unverified.</p></div>"
        approval = _review_html(path)
        review_form = ""
        if rec:
            review_form = f"""
        <details><summary>Human review (records a separate decision only)</summary>
          <form method="POST" action="/review">
            <input type="hidden" name="package" value="{_escape(path.parent.name)}">
            <input type="hidden" name="csrf_token" value="{_escape(csrf_value)}">
            <label>Reviewer <input name="reviewer" required maxlength="200"></label>
            <label>Notes <input name="notes" maxlength="1000"></label>
            <label>Decision
              <select name="decision"><option>approve</option><option>reject</option><option>request_more_investigation</option></select>
            </label>
            <button type="submit">Record decision</button>
          </form>
        </details>"""
        cards.append(f"""
        <article><h2>{sid}</h2><p class="title">{title}</p>
        <div class="grid"><div><b>Failure domain</b><p>{domain}</p></div>
        <div><b>Root cause</b><p>{rc}</p></div></div>
        <p><b>Explanation</b> {summary}</p>
        <p><b>Confidence</b> {conf_text}</p>
        {f'<p><b>Missing evidence</b></p><ul>{missing_html}</ul>' if missing_html else ''}
        {rec_html}
        <div class="gate">Package approval gate: <b>PENDING</b> — no change applied</div>{approval}
        {review_form}</article>""")
    body = "\n".join(cards) or '<p>No packages yet. Run <code>python -m agent.level2_cli run &lt;bundle&gt;</code>.</p>'
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Incident Agent — Level 2 Review</title>
    <style>body{{font-family:system-ui,Arial;margin:0;background:#f5f7fb;color:#172033}}header{{background:#1b2544;color:white;padding:24px 32px}}main{{max-width:1100px;margin:auto;padding:24px}}article{{background:white;border:1px solid #dde3ee;border-radius:12px;padding:18px;margin:16px 0;box-shadow:0 2px 10px #00000008}}h2{{margin:0 0 4px}}.title{{color:#667085}}.grid{{display:grid;grid-template-columns:1fr 2fr;gap:16px}}.recommend{{background:#f6f8fc;border-radius:8px;padding:12px;margin-top:10px}}.recommend.none{{background:#fff7ed}}.gate{{background:#eef6ff;border-left:4px solid #3b82f6;padding:10px;margin:12px 0}}.approval{{background:#f0fdf4;border-left:4px solid #16a34a;padding:10px;margin:12px 0}}form{{display:grid;grid-template-columns:repeat(2,minmax(160px,1fr));gap:10px}}label{{display:grid;gap:4px}}button{{background:#1b2544;color:white;border:0;border-radius:6px;padding:10px}}code{{background:#eef2f7;padding:2px 5px}}</style></head>
    <body><header><h1>Incident Agent · Level 2 Review</h1><p>Evidence-grounded proposals — nothing is applied automatically</p></header>
    <main>{body}</main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _allowed_hosts(self) -> set[str]:
        host, port = self.server.server_address[:2]
        names = ["127.0.0.1", "localhost", "[::1]"]
        if host not in ("127.0.0.1", "::1", "localhost"):
            names.append(str(host))
        allowed = {f"{name}:{port}" for name in names}
        if port == 80:
            allowed.update(names)
        return allowed

    def _allowed_origins(self) -> set[str]:
        return {f"http://{host}" for host in self._allowed_hosts()}

    def _host_and_origin_ok(self, *, require_origin: bool = True) -> tuple[bool, str]:
        host = (self.headers.get("Host") or "").strip().lower()
        if not host or host not in self._allowed_hosts():
            return False, "invalid Host header"
        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin:
            if origin not in self._allowed_origins():
                return False, "cross-origin request rejected"
            return True, ""
        referer = (self.headers.get("Referer") or "").strip()
        if referer:
            parsed_ref = urlparse(referer)
            ref_origin = f"{parsed_ref.scheme}://{parsed_ref.netloc}".lower()
            if ref_origin in self._allowed_origins():
                return True, ""
            return False, "cross-origin referrer rejected"
        if not require_origin:
            # Top-level browser navigation is a read-only GET with no
            # Origin/Referer; the Host allowlist protects it. State-changing
            # POSTs still require same-origin Origin/Referer and a CSRF token.
            return True, ""
        return False, "missing same-origin Origin/Referer header"

    def end_headers(self) -> None:
        for name, value in _SECURITY_HEADERS.items():
            self.send_header(name, value)
        super().end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            body = b'{"status":"ok","mode":"review_only","mutation_enabled":false}'
            self._respond(200, body, "application/json")
            return
        if parsed.path.startswith("/explain/"):
            sid = parsed.path.split("/", 2)[-1]
            try:
                path = _resolve_package_id(sid)
                data = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, FileNotFoundError, OSError, json.JSONDecodeError):
                self.send_error(404)
                return
            body = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
            self._respond(200, body, "application/json")
            return
        if parsed.path != "/":
            self.send_error(404)
            return
        ok, reason = self._host_and_origin_ok(require_origin=False)
        if not ok:
            body = f"<h1>Request rejected</h1><p>{_escape(reason)}</p>".encode("utf-8")
            self._respond(403, body, "text/html; charset=utf-8")
            return
        body = _page().encode("utf-8")
        self._respond(200, body, "text/html; charset=utf-8")

    def _respond(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if urlparse(self.path).path != "/review":
            self.send_error(404)
            return
        ok, reason = self._host_and_origin_ok()
        if not ok:
            body = f"<h1>Review rejected</h1><p>{_escape(reason)}</p>".encode("utf-8")
            self._respond(403, body, "text/html; charset=utf-8")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length <= 0 or length > _MAX_FORM_BYTES:
            body = b"<h1>Review rejected</h1><p>Invalid request size.</p><a href='/'>Back</a>"
            self._respond(400, body, "text/html; charset=utf-8")
            return
        form = parse_qs(self.rfile.read(length).decode("utf-8", errors="replace"))
        supplied_value = form.get("csrf_token", [""])[0]
        if not supplied_value or not hmac.compare_digest(supplied_value, _CSRF_VALUE):
            body = b"<h1>Review rejected</h1><p>Invalid or missing CSRF token.</p>"
            self._respond(403, body, "text/html; charset=utf-8")
            return
        from agent.approval import ApprovalIntegrityError, apply_review

        try:
            package_id = form["package"][0]
            path = _resolve_package_id(package_id)
            apply_review(
                path,
                decision=form["decision"][0],
                reviewer=form["reviewer"][0],
                notes=form.get("notes", [""])[0],
            )
            body = b'<h1>Decision recorded</h1><p>No remediation was applied. <a href="/">Back</a></p>'
            self._respond(200, body, "text/html; charset=utf-8")
        except ApprovalIntegrityError as exc:
            body = (
                f"<h1>Review rejected</h1><p>Approval integrity error: {_escape(exc)}</p>"
                "<a href='/'>Back</a>"
            ).encode("utf-8")
            self._respond(409, body, "text/html; charset=utf-8")
        except (KeyError, ValueError, FileNotFoundError) as exc:
            body = (f"<h1>Review rejected</h1><p>{_escape(exc)}</p><a href='/'>Back</a>").encode("utf-8")
            self._respond(400, body, "text/html; charset=utf-8")


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 8787), Handler)
    print("Level 2 UI: http://127.0.0.1:8787")
    print("Stop with Ctrl-C — no incident changes are applied.")
    server.serve_forever()


if __name__ == "__main__":
    raise SystemExit(main())
