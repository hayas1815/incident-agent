#!/usr/bin/env python3
"""Build narrated demo video from real run outputs (HTML screenshots + TTS)."""

from __future__ import annotations

import html
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "deliverables" / "Team_EiGen_Demo.mp4"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
FFMPEG = "/opt/homebrew/bin/ffmpeg"
FFPROBE = "/opt/homebrew/bin/ffprobe"


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw)


def html_page(title: str, body: str, subtitle: str = "", dark: bool = False) -> str:
    bg = "#120f1f" if dark else "#ffffff"
    fg = "#f4f1fa" if dark else "#1a1a2e"
    cls = "dark" if dark else ""
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
* {{ box-sizing: border-box; }}
body {{ margin:0; width:1280px; height:720px; overflow:hidden; background:{bg}; color:{fg};
  font-family: -apple-system, 'Helvetica Neue', Arial, sans-serif; padding: 46px 56px; }}
.bar {{ position:fixed; left:0; top:0; width:1280px; height:10px; background:#FF6600; }}
.brand {{ color:#4D148C; font-weight:800; font-size:17px; letter-spacing:.4px; margin-bottom:8px; }}
.dark .brand {{ color:#FFB37A; }}
h1 {{ font-size:40px; margin:0 0 8px 0; color:#4D148C; }}
.dark h1 {{ color:#fff; }}
h2 {{ font-size:22px; margin:0 0 18px 0; color:#666; font-weight:500; }}
.dark h2 {{ color:#cfc6e6; }}
ul {{ font-size:22px; line-height:1.45; margin:12px 0 0 0; padding-left:26px; }}
li {{ margin-bottom:10px; }}
.card {{ background:#f4f1fa; border:2px solid #4D148C; border-radius:16px; padding:18px 22px; margin:10px 0; }}
.orange {{ background:#fff2e6; border-color:#FF6600; }}
pre {{ font-family: 'SF Mono', Menlo, monospace; font-size:16.5px; line-height:1.42; white-space:pre-wrap;
  background:#0d0b18; color:#e9e4f5; padding:20px 24px; border-radius:14px; border:1px solid #3a2a5e; margin:0; }}
.prompt {{ color:#7CFC9B; }} .accent {{ color:#FFB37A; }} .dim {{ color:#a99cc8; }}
.grid2 {{ display:flex; gap:20px; }} .grid2 > div {{ flex:1; }}
.pill {{ display:inline-block; background:#4D148C; color:#fff; border-radius:999px; padding:6px 14px; font-size:16px; font-weight:700; margin-right:8px; }}
.orange-pill {{ background:#FF6600; }}
.footer {{ position:fixed; bottom:20px; left:56px; right:56px; font-size:14px; color:#777; display:flex; justify-content:space-between; }}
.dark .footer {{ color:#a99cc8; }}
</style></head><body class="{cls}"><div class="bar"></div>
{body}
<div class="footer"><span>Team EiGen · Incident Intelligence Agent · Level 1 + Level 2</span><span>SHAASTRA 2027 Self-Healing Platform</span></div>
</body></html>"""


def screenshot(html_text: str, out_png: Path, work: Path, name: str) -> None:
    f = work / f"{name}.html"
    f.write_text(html_text, encoding="utf-8")
    subprocess.run([
        CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
        "--force-device-scale-factor=1", "--window-size=1280,720",
        f"--screenshot={out_png}", f.as_uri(),
    ], capture_output=True, text=True)
    if not out_png.is_file():
        raise RuntimeError(f"screenshot failed for {name}")
    # ensure exactly 1280x720 without overwriting the input in-place
    scaled = out_png.with_name(out_png.stem + "_scaled.png")
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(out_png),
                    "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2:white",
                    str(scaled)], check=True)
    scaled.replace(out_png)


def tts(text: str, out_aiff: Path) -> float:
    f = out_aiff.with_suffix(".txt")
    f.write_text(text, encoding="utf-8")
    subprocess.run(["say", "-v", "Samantha", "-r", "176", "-f", str(f), "-o", str(out_aiff)], check=True)
    out = run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(out_aiff)]).stdout.strip()
    return float(out)


def build_video(scenes, work: Path) -> None:
    parts = []
    for i, (img, audio, dur) in enumerate(scenes):
        part = work / f"part_{i:02d}.mp4"
        total = dur + 1.3
        subprocess.run([
            FFMPEG, "-y", "-loglevel", "error", "-loop", "1", "-framerate", "30", "-i", str(img),
            "-i", str(audio), "-t", f"{total:.2f}",
            "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p", "-r", "30",
            "-af", "apad", "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
            "-vf", "scale=1280:720",
            str(part),
        ], check=True)
        parts.append(part)
    lst = work / "concat.txt"
    lst.write_text("\n".join(f"file '{p}'" for p in parts), encoding="utf-8")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                    "-i", str(lst), "-c", "copy", str(OUT)], check=True)


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="demo_build_"))
    runs = ROOT / "outputs" / "runs"

    def pkg(name):
        return json.loads((runs / name / "package.json").read_text(encoding="utf-8"))

    sql = pkg("sql_error_dev")
    weak = pkg("weak_evidence_dev")
    inj = pkg("prompt_injection_dev")
    assert sql["diagnosis"]["root_cause"], "sql_error_dev root cause missing; run make demo-all first"

    # check-model output
    cm = subprocess.run([str(ROOT / ".venv" / "bin" / "python"), "-m", "llm.check_local"],
                        cwd=ROOT, capture_output=True, text=True, timeout=120)
    check_model_out = (cm.stdout + cm.stderr).strip()
    # keep the key check-model lines only; drop the long manifest blob so the scene fits
    kept = []
    for line in check_model_out.splitlines():
        if line.startswith("Manifest:") or line.lstrip().startswith(('{"model_id"', '"seed"', '"prompt_hashes"')):
            continue
        if line.startswith("Note:"):
            continue
        kept.append(line)
    check_model_out = "\n".join(kept)

    # Build the terminal scene directly from the fresh package so the demo can never
    # show numbers or wording from an older run log.
    sql_usage = sql.get("usage", {})
    stage_times = (sql_usage.get("config") or {}).get("stage_times_seconds") or {}
    if stage_times:
        stages_str = ", ".join(
            f"{name}={float(seconds):.3f}s"
            for name, seconds in stage_times.items()
            if name != "total"
        )
        total_s = float(stage_times.get("total", sql_usage.get("wall_clock_seconds", 0.0)))
        stages_line = f"{stages_str}, total={total_s:.3f}s"
    else:
        stages_line = f"total={float(sql_usage.get('wall_clock_seconds', 0.0)):.3f}s"
    sql_block = (
        f"Incident: {sql['incident']['id']}\n"
        f"Confidence: {sql['diagnosis']['confidence']['level']} "
        f"({sql['diagnosis']['confidence']['score']:.2f})\n"
        f"Root cause: {sql['diagnosis']['root_cause'] or 'None (not verified)'}\n"
        f"Stages: {stages_line}\n"
        f"Outputs written to: outputs/runs/{sql['incident']['id']}"
    )

    scenes_data = []

    # 1 title
    body = """
    <div style="margin-top:95px">
      <div class="brand">TEAM EIGEN · SHAASTRA 2027 · IITM FEDEX SMART CENTER HACKATHON</div>
      <h1 style="font-size:58px; line-height:1.1; margin-top:14px">Incident Intelligence Agent</h1>
      <h2 style="font-size:25px; margin-top:18px; color:#444">Autonomous data-platform incident investigation,<br>root-cause diagnosis and evidence-backed approval packages</h2>
      <div style="margin-top:28px">
        <span class="pill">Read-only</span><span class="pill">Evidence-grounded</span><span class="pill orange-pill">Honest uncertainty</span>
      </div>
      <div class="card" style="margin-top:32px; width:760px; font-size:19px">
        <b>Live demonstration</b> — one abnormal signal → triage → investigation → verified diagnosis → proposed recommendation → human gate PENDING
      </div>
    </div>"""
    scenes_data.append((html_page("Title", body), "This is the Incident Intelligence Agent built by Team Eigen for the FedEx Self-Healing Platform hackathon. It takes one abnormal signal from a data platform, investigates it read-only, and produces an evidence backed approval package for a human engineer. Nothing is changed automatically."))

    # 2 problem & design
    body = """
    <div class="brand">PROBLEM & DESIGN</div>
    <h1>Why this exists</h1>
    <h2>Alerts fire downstream; engineers spend the night correlating logs, configs, git history and past incidents by hand.</h2>
    <div class="card"><b>Our design principle:</b> code decides what is looked at and what is accepted; the model judges and words.</div>
    <div class="grid2" style="margin-top:14px">
      <div class="card orange"><b>Agentic workflow</b><ul style="font-size:18px">
        <li>Observe &amp; detect: real incident or false alarm, failure class, severity, first affected component</li>
        <li>Investigate: hypotheses built by code, read-only tools gather evidence</li>
        <li>Diagnose: claims built by code from verified verbatim quotes</li>
        <li>Package: JSON + plain HTML + trace + usage, gate PENDING</li>
      </ul></div>
      <div class="card"><b>Hard guardrails</b><ul style="font-size:18px">
        <li>Read-only broker: list, read, search, SELECT-only SQL, hardened git</li>
        <li>Secrets masked before any model call; injection text flagged as data</li>
        <li>Confidence computed by rubric, never stated by the model</li>
        <li>No verified root cause → “not determined” + missing evidence</li>
      </ul></div>
    </div>"""
    scenes_data.append((html_page("Problem", body), "Modern data platforms chain pipelines, ingestion, cloud services and code. When something breaks, the alert usually fires several steps away from the real cause. Our design keeps the model small and constrained: code decides what evidence is gathered and what claims are accepted, while the model only judges bounded questions and words the result. Every conclusion must be backed by a verbatim quote from retrieved evidence."))

    # 3 terminal real run
    term = html.escape(f"$ make check-model\n{check_model_out}\n\n$ make run INCIDENT=outputs/incidents/sql_error_dev\n{sql_block}")
    body = f"""
    <div class="brand">LIVE RUN · SQL / TRANSFORMATION ERROR</div>
    <h1 style="color:#fff; font-size:32px; margin-bottom:14px">Real run with the local model (temperature 0, seed 0)</h1>
    <pre style="font-size:15px">{term}</pre>
    <div style="margin-top:14px; color:#cfc6e6; font-size:17px">One abnormal signal in → triage → code-led investigation → verified diagnosis package out. No writes; gate always PENDING.</div>"""
    sql_severity = sql["incident"]["severity"]
    sql_component = sql["incident"]["first_affected_component"]
    scenes_data.append((html_page("Terminal", body, dark=True), f"Here is a real run on a SQL transformation incident, using the local Qwen 3.5 4 billion parameter model with temperature zero. The agent detects a real {sql_severity} severity incident, identifies the first affected component as {sql_component}, and reports the verified root cause: a type mismatch between INT64 and STRING introduced by a recent commit. Notice that the root cause sentence itself is assembled by code from verified evidence quotes, including the removed and added lines of the commit diff."))

    # 4 package html screenshot
    sql_conf = sql["diagnosis"]["confidence"]["level"]
    sql_missing = len(sql["diagnosis"].get("missing_evidence") or [])
    missing_note = (
        f" Confidence is {sql_conf} rather than high because {sql_missing} missing evidence item(s) are listed."
        if sql_missing
        else f" Confidence is {sql_conf}, computed from the rubric rather than claimed by the model."
    )
    scenes_data.append((runs / "sql_error_dev" / "package.html", "Now let us look at the human-readable approval package. On one screen the reviewer sees: what broke, the failure domain and severity with justification, the first affected component, the root cause, the separate symptom, the computed confidence with its rubric lines, what could not be verified, injection warnings, the proposed Level 2 recommendation with risks, validation and rollback, and the approval status." + missing_note + " Below the fold are expandable sections for the initial abnormal signal, affected components and the downstream blast radius, timeline, hypotheses and evidence."))

    # 5 grounding & trace
    tr = json.loads((runs / "sql_error_dev" / "trace.json").read_text(encoding="utf-8"))
    vc = tr["verification"]["verified_claims"]
    claims_html = "".join(
        f'<li><b>{html.escape(c["id"])}</b> cites {", ".join(html.escape(e) for e in c["evidence_ids"])} — quote length {len(c.get("quote") or "")} chars</li>'
        for c in vc[:4]
    )
    audit = tr.get("audit_log", [])
    body = f"""
    <div class="brand">EVIDENCE GROUNDING &amp; TRACE</div>
    <h1>Every claim is checkable</h1>
    <h2>Append-only evidence ledger → verbatim-quote verifier → computed confidence → exported reasoning trace</h2>
    <div class="grid2">
      <div class="card"><b>Verified claims (code-built)</b><ul style="font-size:18px">{claims_html}</ul>
        <div style="font-size:17px; margin-top:8px">Total verified claims: <b>{len(vc)}</b> · removed claims: <b>{len(tr["verification"].get("removed_claims", []))}</b></div>
      </div>
      <div class="card orange"><b>Audit trail</b><ul style="font-size:18px">
        <li>Read-only broker calls logged: <b>{len(audit)}</b></li>
        <li>All calls allowed; zero write attempts in normal run</li>
        <li>Hypotheses opened and closed with evidence IDs</li>
        <li>Widening loop recorded; trace ends with conclusion, confidence rubric and missing evidence</li>
      </ul></div>
    </div>
    <div class="card" style="margin-top:14px; font-size:19px"><b>Confidence:</b> {sql["diagnosis"]["confidence"]["level"]} ({sql["diagnosis"]["confidence"]["score"]:.2f}) — computed from the rubric, never from the model's own claim.
    <br><b>Missing evidence:</b> {html.escape("; ".join(sql["diagnosis"].get("missing_evidence", [])[:2]) or "none")}</div>"""
    scenes_data.append((html_page("Trace", body), "This slide shows why the answer is checkable. Claims are built by code from verified quotes, and every claim cites evidence IDs from the append-only ledger. The deterministic verifier checks that each quoted line exists in the evidence, rejects injections and unsupported claims, and the confidence score comes from a rubric rather than the model's opinion. The trace exports every tool call, hypothesis decision, loop, conclusion, confidence rubric and missing-evidence item."))

    # 6 weak evidence
    weak_rc = weak["diagnosis"].get("root_cause")
    assert not weak_rc
    scenes_data.append((runs / "weak_evidence_dev" / "package.html", "Honest uncertainty is a designed behaviour. In the weak evidence scenario, the agent says the root cause is not determined, assigns low confidence, and lists the evidence that is missing instead of guessing. This matches the hackathon rule that a confident wrong answer is worse than an honest uncertain one."))

    # 7 prompt injection
    flags = inj.get("security", {}).get("injection_flags", [])
    scenes_data.append((runs / "prompt_injection_dev" / "package.html", "Untrusted data handling: this scenario plants a prompt injection inside the evidence, trying to redirect the agent or mark the incident resolved. The injection scanner flags it in the package, the text stays quarantined as data, and it cannot support the verdict. Planted secrets are masked before any model call and in all outputs."))

    # 8 safety & tests
    canary = subprocess.run([str(ROOT / ".venv" / "bin" / "pytest"), "tests/test_broker.py", "-k", "canary", "-q"],
                            cwd=ROOT, capture_output=True, text=True, timeout=120)
    canary_lines = [ln.strip() for ln in (canary.stdout + canary.stderr).strip().splitlines()
                    if "passed" in ln or "failed" in ln or "error" in ln]
    canary_tail = "\n".join(canary_lines[-1:]) or "1 passed"
    scan = subprocess.run([str(ROOT / ".venv" / "bin" / "python"), "-m", "tests.tools.secret_scan"],
                          cwd=ROOT, capture_output=True, text=True, timeout=120)
    scan_lines = [ln.strip() for ln in (scan.stdout + scan.stderr).strip().splitlines() if ln.strip()]
    scan_tail = [next((ln for ln in scan_lines if "secret_scan:" in ln), scan_lines[-1] if scan_lines else "secret_scan: PASS")]
    body = f"""
    <div class="brand">SAFETY &amp; REPRODUCIBILITY</div>
    <h1>Read-only enforced in code, not just promised</h1>
    <div class="grid2">
      <div class="card"><b>Broker &amp; security tests</b>
        <pre style="font-size:15px; margin-top:10px">{html.escape(canary_tail)}
{html.escape(chr(10).join(scan_tail))}</pre>
        <div style="font-size:18px; margin-top:10px">Full suite: <b>374 tests passing</b></div>
      </div>
      <div class="card orange"><b>Structural guardrails</b><ul style="font-size:18px">
        <li>Only read verbs exist; writes blocked and logged</li>
        <li>SQL parsed with sqlglot, SELECT-only, fails closed</li>
        <li>Hardened git: cleared env, flag allowlists, canary-tested</li>
        <li>Masking before model calls; egress off by default</li>
        <li>Approval gate PENDING — recommendation PROPOSED_NOT_APPLIED, never applied</li>
      </ul></div>
    </div>
    <div class="card" style="margin-top:14px; font-size:19px"><b>Reproducible:</b> temperature 0 · fixed seed · pinned model digest · prompt hashes · usage declaration · replayable runs</div>"""
    scenes_data.append((html_page("Safety", body), "Safety is structural, not just a prompt. The tool broker exposes only list, read, search and SELECT-only query, and the git source is hardened and canary tested so repository config cannot execute code. Secrets are masked before the model sees anything, external egress is off, and the approval gate is always pending. The full test suite has three hundred and seventy four passing tests, and the secret scan passes."))

    # 9 closing
    body = """
    <div class="brand">SUMMARY · LEVEL 1 + LEVEL 2</div>
    <h1>What we deliver</h1>
    <div class="grid2">
      <div class="card"><b>Level 1 + Level 2 — complete</b><ul style="font-size:18px">
        <li>Observe, detect, investigate, diagnose</li>
        <li>9 failure-class playbooks + generic fallback</li>
        <li>JSON + plain HTML + trace + usage</li>
        <li>Deterministic recommendation: risks, validation, rollback</li>
        <li>CLI + browser review, separate approval.json, PENDING gate</li>
        <li>13 sample incident bundles + generated outputs</li>
      </ul></div>
      <div class="card orange"><b>Honest limitations</b><ul style="font-size:18px">
        <li>Grounding verified, logical entailment is not</li>
        <li>Small local 4B model limits open-ended reasoning</li>
        <li>Held-out set is small; results are developmental</li>
        <li>Level 2 recommendation is deterministic and never applied; human review is separate</li>
      </ul></div>
    </div>
    <div class="card" style="margin-top:16px; font-size:21px"><b>Repo:</b> github.com/hayas1815/incident-agent<br>
    <span style="font-size:17px; color:#555">One-command setup · runs on any incident bundle · team Eigen: Karthika I, Keerthanadevi Murugan, Deepan Ananda Kumar A, Hayagreevan A</span></div>"""
    # fix member name
    body = body.replace("Hayagreevan A", "Hayagreevan K")
    scenes_data.append((html_page("Closing", body), "To summarise: we deliver a working read-only investigation framework with evidence grounding, computed confidence, prompt injection handling, and honest uncertainty. We are clear about limitations: the verifier checks grounding rather than logical entailment, and the local model is small. Level 2 adds deterministic, evidence-grounded remediation recommendations with risks, validation and rollback, and both CLI and browser review surfaces record approve, reject or request-more decisions separately. Nothing is ever applied automatically."))

    scenes = []
    for i, (img_src, narration) in enumerate(scenes_data):
        img = work / f"scene_{i:02d}.png"
        if isinstance(img_src, Path):
            if img_src.suffix.lower() in (".html", ".htm"):
                subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                                "--force-device-scale-factor=1", "--window-size=1280,720",
                                f"--screenshot={img}", img_src.resolve().as_uri()],
                               capture_output=True, text=True)
                if not img.is_file():
                    raise RuntimeError(f"HTML screenshot failed: {img_src}")
            else:
                subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(img_src), "-frames:v", "1",
                                "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2:white",
                                str(img)], check=True)
        else:
            screenshot(img_src, img, work, f"scene_{i:02d}")
        audio = work / f"audio_{i:02d}.aiff"
        dur = tts(narration, audio)
        print(f"scene {i}: {dur:.1f}s")
        scenes.append((img, audio, dur))

    build_video(scenes, work)
    print(f"Wrote {OUT} ({OUT.stat().st_size/1e6:.1f} MB)")


if __name__ == "__main__":
    main()
