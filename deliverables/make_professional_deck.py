#!/usr/bin/env python3
"""Build a polished, non-technical-friendly presentation PDF + PPTX (14 slides)."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import subprocess
import zipfile
from pathlib import Path

from PIL import Image
from pptx import Presentation
from pptx.util import Inches

ROOT = Path(__file__).resolve().parent.parent
OUT_PDF = ROOT / "deliverables" / "Team_EiGen_Presentation.pdf"
OUT_PPTX = ROOT / "deliverables" / "Team_EiGen_Presentation.pptx"
RUNS = ROOT / "outputs" / "runs"
CHROME = os.environ.get("CHROME_PATH") or next(
    (candidate for candidate in (
        shutil.which("chrome"),
        shutil.which("chrome.exe"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        r"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
        r"C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
    ) if candidate and Path(candidate).is_file()),
    None,
)
W, H = 1600, 900


def _load_json(path: Path, default: dict) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else default
    except (OSError, json.JSONDecodeError):
        return default


# Counts come from `python -m tests.tools.score_runs`, which scores the exact
# packages in outputs/runs against tests/expected/*.json. They are phrase and
# component checks, not a measure of true causal accuracy; slide 12 says so.
FINAL_STATS = _load_json(
    ROOT / "outputs" / "final_stats.json",
    {
        "dev_checks": [0, 0], "held_checks": [0, 0],
        "dev_rc": 0, "dev_total": 0, "held_rc": 0, "held_total": 0,
        "wrong_high": 0,
    },
)


def _load_run_packages() -> list[dict]:
    packages: list[dict] = []
    if RUNS.is_dir():
        for package_path in sorted(RUNS.glob("*/package.json")):
            package = _load_json(package_path, {})
            if package:
                packages.append(package)
    if packages:
        return packages

    submission_zip = ROOT / "deliverables" / "Team_EiGen_Final_Submission.zip"
    if submission_zip.is_file():
        with zipfile.ZipFile(submission_zip) as archive:
            for name in sorted(archive.namelist()):
                if name.startswith("Team_EiGen_Final_Submission/Generated_Outputs/") and name.endswith("/package.json"):
                    try:
                        package = json.loads(archive.read(name).decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    if isinstance(package, dict):
                        packages.append(package)
    return packages


RUN_PACKAGES = _load_run_packages()
SQL_PKG = next((pkg for pkg in RUN_PACKAGES if (pkg.get("incident") or {}).get("id") == "sql_error_dev"), {})
RUN_TOTALS = {"runs": 0, "input_tokens": 0, "output_tokens": 0, "model_calls": 0,
              "wall_seconds": 0.0, "pending": 0, "total_packages": 0}
for _pkg in RUN_PACKAGES:
    RUN_TOTALS["runs"] += 1
    RUN_TOTALS["total_packages"] += 1
    _usage = _pkg.get("usage") or {}
    _cfg = _usage.get("config") or {}
    RUN_TOTALS["input_tokens"] += int(_usage.get("input_tokens") or 0)
    RUN_TOTALS["output_tokens"] += int(_usage.get("output_tokens") or 0)
    RUN_TOTALS["model_calls"] += int(_cfg.get("model_calls") or 0)
    RUN_TOTALS["wall_seconds"] += float(_usage.get("wall_clock_seconds") or 0.0)
    if (_pkg.get("approval_gate") or {}).get("decision") == "PENDING":
        RUN_TOTALS["pending"] += 1

AVG_WALL_S = (RUN_TOTALS["wall_seconds"] / RUN_TOTALS["runs"]) if RUN_TOTALS["runs"] else 0.0
SQL_DIAG = SQL_PKG.get("diagnosis") or {}
SQL_CONF = SQL_DIAG.get("confidence") or {}
SQL_INCIDENT = SQL_PKG.get("incident") or {}
SQL_EVIDENCE_IDS: list[str] = []
for _claim in SQL_DIAG.get("claims") or []:
    for _eid in _claim.get("evidence_ids") or []:
        if _eid not in SQL_EVIDENCE_IDS:
            SQL_EVIDENCE_IDS.append(_eid)
HIGH_CONF_COUNT = sum(
    1
    for _pkg in RUN_PACKAGES
    if str((_pkg.get("diagnosis") or {}).get("confidence", {}).get("level", "")).lower() == "high"
)
REC_COUNT = sum(1 for _pkg in RUN_PACKAGES if _pkg.get("recommendation") is not None)
PROBABLE_COUNT = sum(
    1
    for _pkg in RUN_PACKAGES
    if str(
        ((_pkg.get("diagnosis") or {}).get("causal_assessment") or {}).get("classification", "")
    ).upper()
    == "PROBABLE_CAUSE"
)
SQL_FIRST_EVIDENCE = SQL_EVIDENCE_IDS[0] if SQL_EVIDENCE_IDS else "verified evidence"
SQL_CONF_LABEL = str(SQL_CONF.get("level") or "unknown").lower()
SQL_CONF_SCORE = f"{float(SQL_CONF.get('score') or 0.0):.2f}"

PURPLE = "#4D148C"
ORANGE = "#FF6600"
DARK = "#241a3a"
GREY = "#5c5670"
LIGHT = "#f5f2fb"
WARM = "#fff3e7"
MINT = "#e9f7ef"
RED = "#c62828"

BASE_CSS = f"""
* {{ box-sizing: border-box; }}
html, body {{ margin:0; padding:0; width:{W}px; height:{H}px; overflow:hidden; }}
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Helvetica Neue', Arial, sans-serif;
       color:{DARK}; background:#fff; -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
.slide {{ position:relative; width:{W}px; height:{H}px; padding:54px 76px 70px; background:#fff; overflow:hidden; }}
.topbar {{ position:absolute; left:0; top:0; width:{W}px; height:12px; background:linear-gradient(90deg,{PURPLE} 0%,{PURPLE} 55%,{ORANGE} 55%,{ORANGE} 100%); }}
.kicker {{ font-size:20px; letter-spacing:2px; font-weight:800; color:{ORANGE}; text-transform:uppercase; margin-bottom:8px; }}
h1 {{ font-size:52px; line-height:1.08; margin:0 0 10px; color:{PURPLE}; letter-spacing:-0.8px; }}
h2.sub {{ font-size:25px; line-height:1.3; margin:0 0 26px; color:{GREY}; font-weight:500; }}
.footer {{ position:absolute; left:76px; right:76px; bottom:22px; display:flex; justify-content:space-between;
          font-size:16px; color:#8b849d; border-top:1px solid #e8e2f3; padding-top:10px; }}
.card {{ background:{LIGHT}; border:2px solid #d9cdea; border-radius:20px; padding:22px 26px; }}
.card.orange {{ background:{WARM}; border-color:#ffcfa8; }}
.card.mint {{ background:{MINT}; border-color:#b9e6cb; }}
.card.purple {{ background:{PURPLE}; border-color:{PURPLE}; color:#fff; }}
.card h3 {{ margin:0 0 8px; font-size:26px; color:{PURPLE}; }}
.card.orange h3 {{ color:#b84a00; }}
.card.mint h3 {{ color:#1c7a45; }}
.card.purple h3 {{ color:#fff; }}
.card p, .card li {{ font-size:21px; line-height:1.42; margin:0; color:#3b3350; }}
.card.purple p {{ color:#efe8fb; }}
.pill {{ display:inline-block; border-radius:999px; padding:8px 18px; font-size:19px; font-weight:800; margin-right:10px; }}
.pill.purple {{ background:#efe7fb; color:{PURPLE}; }}
.pill.orange {{ background:#ffe6cf; color:#a63f00; }}
.pill.green {{ background:#dcf4e5; color:#17683a; }}
.pill.red {{ background:#fde2e2; color:#a61b1b; }}
.grid2 {{ display:flex; gap:26px; }}
.grid3 {{ display:flex; gap:22px; }}
.grid4 {{ display:flex; gap:18px; }}
.col {{ flex:1; min-width:0; }}
.center {{ text-align:center; }}
.big {{ font-size:64px; font-weight:900; color:{PURPLE}; line-height:1; }}
.label {{ font-size:18px; color:{GREY}; margin-top:8px; }}
.arrow {{ font-size:40px; color:{ORANGE}; font-weight:900; display:flex; align-items:center; }}
.check {{ color:#178a4c; font-weight:900; }}
.tag {{ position:absolute; right:76px; top:44px; font-size:17px; font-weight:800; color:{PURPLE}; background:#efe7fb; border-radius:999px; padding:8px 18px; }}
"""


def slide(kicker: str, title: str, subtitle: str, body: str, page: int, total: int = 14, tag: str = "") -> str:
    tag_html = f'<div class="tag">{tag}</div>' if tag else ""
    sub_html = f'<h2 class="sub">{subtitle}</h2>' if subtitle else ""
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{BASE_CSS}</style></head><body>
<div class="slide">
  <div class="topbar"></div>{tag_html}
  <div class="kicker">{kicker}</div>
  <h1>{title}</h1>{sub_html}
  {body}
  <div class="footer"><span>Team EiGen · Incident Intelligence Agent · SHAASTRA 2027 Self-Healing Platform</span><span>{page} / {total}</span></div>
</div></body></html>"""


slides = []

# 1 — Title
slides.append(f"""<!doctype html><html><head><meta charset="utf-8"><style>{BASE_CSS}
.slide {{ background: radial-gradient(circle at 82% 24%, #7b34c9 0%, #4d148c 38%, #2e0b58 100%); color:#fff; padding:74px 90px; }}
.topbar {{ background:{ORANGE}; }}
.hero {{ margin-top:72px; max-width:1020px; }}
.hero .kicker {{ color:#ffb37a; }}
.hero h1 {{ color:#fff; font-size:76px; margin:12px 0 16px; letter-spacing:-2px; }}
.hero h2 {{ color:#e9defa; font-size:31px; line-height:1.32; font-weight:500; margin:0 0 34px; max-width:940px; }}
.chips .pill {{ font-size:21px; padding:11px 22px; margin-right:14px; }}
.team {{ position:absolute; left:90px; bottom:54px; font-size:20px; color:#d9c9f0; line-height:1.5; }}
.orb {{ position:absolute; right:90px; top:150px; width:390px; height:390px; border-radius:50%; background:rgba(255,255,255,.08); border:2px solid rgba(255,255,255,.22); }}
.orb2 {{ position:absolute; right:165px; top:235px; width:240px; height:240px; border-radius:50%; background:rgba(255,102,0,.22); border:2px solid rgba(255,179,122,.55); }}
.evidence-card {{ position:absolute; right:118px; top:300px; width:340px; transform:rotate(-3deg); background:#fff; color:{DARK}; border-radius:20px; padding:24px 26px; box-shadow:0 22px 60px rgba(0,0,0,.28); }}
.evidence-card .t1 {{ font-weight:900; color:{PURPLE}; font-size:22px; margin-bottom:10px; }}
.evidence-card .t2 {{ font-size:18px; line-height:1.45; color:#3b3350; }}
.evidence-card .t3 {{ margin-top:14px; font-size:16px; font-weight:800; color:#178a4c; }}
</style></head><body><div class="slide">
<div class="topbar"></div>
<div class="hero">
  <div class="kicker">Team EiGen · SHAASTRA 2027 · IITM FedEx SMART Center Hackathon</div>
  <h1>Incident Intelligence<br>Agent</h1>
  <h2>The AI detective that finds out why a data pipeline broke — and proves its answer with real evidence.</h2>
  <div class="chips"><span class="pill purple">🔍 Investigates by itself</span><span class="pill green">🛡️ Read-only</span><span class="pill orange">⚖️ Honest about doubt</span></div>
</div>
<div class="orb"></div><div class="orb2"></div>
<div class="evidence-card">
  <div class="t1">✅ Verified answer</div>
  <div class="t2">“A code change introduced a wrong data type in a join. That broke the midnight export.”</div>
  <div class="t3">Evidence {SQL_FIRST_EVIDENCE} · Confidence: {SQL_CONF_LABEL} ({SQL_CONF_SCORE}) · Status: PENDING</div>
</div>
<div class="team">Level 1 + Level 2 submission · Detect → Diagnose → Recommend → Human Approval<br>Karthika I · Keerthanadevi Murugan · Deepan Ananda Kumar A · Hayagreevan K<br>github.com/hayas1815/incident-agent</div>
</div></body></html>""")

# 2 — Problem
slides.append(slide("The problem", "The alert is rarely the real cause",
    "When a dashboard shows zero sales at 2 AM, an engineer must become a detective — usually by hand.",
    f"""
    <div class="grid2" style="margin-top:6px">
      <div class="col" style="flex:1.05">
        <div class="card" style="margin-bottom:18px">
          <h3>What happens today</h3>
          <p>One alert fires, but the real problem may be several steps upstream: a renamed field, a bad config, an expired permission or a recent code change.</p>
        </div>
        <div class="grid2">
          <div class="card orange col"><h3>⏱️ Slow</h3><p>Engineers search logs, configs, code history and past incidents at night.</p></div>
          <div class="card orange col"><h3>🎯 Risky</h3><p>An easy first guess can send the team down the wrong path.</p></div>
        </div>
      </div>
      <div class="col" style="flex:1.05">
        <div class="card purple" style="height:100%; padding:26px 28px">
          <h3 style="margin-bottom:16px">Alerts fire far from the cause</h3>
          <div style="display:flex; flex-direction:column; gap:9px; align-items:center">
            <div style="background:#fff;color:{DARK};border-radius:14px;padding:11px 22px;font-size:21px;font-weight:800;width:420px;text-align:center">Source data</div>
            <div class="arrow" style="color:#ffb37a">↓</div>
            <div style="background:#fff;color:{DARK};border-radius:14px;padding:11px 22px;font-size:21px;font-weight:800;width:420px;text-align:center;border:4px solid {ORANGE}">Pipeline job <span style="color:{ORANGE}">← real cause here</span></div>
            <div class="arrow" style="color:#ffb37a">↓</div>
            <div style="background:#fff;color:{DARK};border-radius:14px;padding:11px 22px;font-size:21px;font-weight:800;width:420px;text-align:center">Table goes stale / empty</div>
            <div class="arrow" style="color:#ffb37a">↓</div>
            <div style="background:#ffb37a;color:#3a0b00;border-radius:14px;padding:11px 22px;font-size:21px;font-weight:800;width:420px;text-align:center">Dashboard alert fires ⚠️</div>
          </div>
        </div>
      </div>
    </div>""", 2, tag="Why this matters"))

# 3 — Solution
slides.append(slide("Our solution", "An AI investigator that works while you sleep",
    "It takes one abnormal signal, collects evidence read-only, explains what went wrong, and stops for human approval.",
    f"""
    <div style="display:flex; align-items:stretch; gap:14px; margin-top:14px">
      <div class="card col center" style="padding:24px 18px"><div style="font-size:44px">📡</div><h3 style="margin-top:8px">1 · Signal arrives</h3><p>Alert, failed job, stale table or strange report.</p></div>
      <div class="arrow">→</div>
      <div class="card orange col center" style="padding:24px 18px"><div style="font-size:44px">🔍</div><h3 style="margin-top:8px">2 · AI investigates</h3><p>Reads logs, metadata, configs, git history and past incidents using read-only tools.</p></div>
      <div class="arrow">→</div>
      <div class="card mint col center" style="padding:24px 18px"><div style="font-size:44px">🧾</div><h3 style="margin-top:8px">3 · Diagnosis with proof</h3><p>What broke, where, why, confidence and missing evidence.</p></div>
      <div class="arrow">→</div>
      <div class="card col center" style="padding:24px 18px"><div style="font-size:44px">🧑‍💻</div><h3 style="margin-top:8px">4 · Human decides</h3><p>Reviewer reads one-screen summary and approves, rejects or asks for more.</p></div>
    </div>
    <div class="card purple" style="margin-top:24px; display:flex; align-items:center; justify-content:space-between; gap:28px; padding:20px 30px">
      <div style="font-size:26px; font-weight:900; white-space:nowrap">Advisor, never operator</div>
      <div style="font-size:20.5px; color:#efe8fb">Nothing is changed automatically · every package ends at <b>PENDING</b> · recommendation is clearly marked <b>NOT APPLIED</b></div>
    </div>""", 3, tag="Agent = read-only advisor"))

# 4 — Five jobs
jobs = [
    ("1", "Observe & detect", "Is this a real incident or false alarm? Group alerts, classify failure type and severity, name the first affected component.", "Level 1 · Done", "mint"),
    ("2", "Investigate", "Open competing hypotheses and gather evidence: logs, config, git changes, run history, lineage and past incidents.", "Level 1 · Done", "mint"),
    ("3", "Diagnose", "Separate symptom from root cause. Build the causal chain, cite evidence for every claim, compute confidence and list what is missing.", "Level 1 · Done", "mint"),
    ("4", "Recommend fix", "Propose the smallest safe change in the right file or config, with risks, impact, validation plan and rollback.", "Level 2 · Implemented", "orange"),
    ("5", "Approval package", "One decision-ready package: JSON for machines, HTML for people, trace for auditors. CLI/UI records approve, reject or request-more separately.", "Level 1 + Level 2 · Gate PENDING", "orange"),
]
job_cards = "".join(
    f"""<div class="card {cls}" style="flex:1; padding:18px 18px; position:relative">
      <div style="position:absolute; top:14px; right:16px; font-size:30px; font-weight:900; opacity:.18">{num}</div>
      <h3 style="font-size:23px; margin-bottom:6px">{t}</h3>
      <p style="font-size:17.5px; line-height:1.35">{d}</p>
      <div style="margin-top:12px"><span class="pill {'green' if cls=='mint' else 'orange'}" style="font-size:14px; padding:5px 11px">{badge}</span></div>
    </div>"""
    for num, t, d, badge, cls in jobs
)
slides.append(slide("What the agent does", "Five connected jobs, in order",
    "Level 1 covers detection, investigation, diagnosis and the approval package. Level 2 adds deterministic recommendations with risks, validation, rollback and human review.",
    f'<div style="display:flex; gap:14px; margin-top:18px">{job_cards}</div>'
    f'<div class="card" style="margin-top:22px; padding:16px 24px; font-size:21px; display:flex; gap:34px; align-items:center">'
    f'<span><b>Loop back allowed:</b> if evidence is thin, the agent goes back to gather more and records every loop.</span>'
    f'<span><b>Budget:</b> up to 15 minutes per incident.</span></div>', 4, tag="Level 1 + Level 2 scope"))

# 5 — How it thinks
slides.append(slide("Inside the investigation", "How the agent thinks: like a careful detective",
    "Four simple building blocks turn messy evidence into one explainable story.",
    f"""
    <div class="grid2" style="margin-top:4px">
      <div class="col">
        <div class="card" style="margin-bottom:12px; padding:16px 22px"><h3 style="font-size:23px; margin-bottom:3px">🗂️ Case file</h3><p style="font-size:18.5px">Evidence ledger: everything fetched, with a stable ID (E-001…) so every claim can point to it.</p></div>
        <div class="card orange" style="margin-bottom:12px; padding:16px 22px"><h3 style="font-size:23px; margin-bottom:3px">🗺️ Map</h3><p style="font-size:18.5px">Dependency graph: what feeds what, so the agent can trace upstream and downstream impact.</p></div>
        <div class="card mint" style="margin-bottom:12px; padding:16px 22px"><h3 style="font-size:23px; margin-bottom:3px">🕒 Timeline</h3><p style="font-size:18.5px">What changed when — and whether the cause happened before the symptom.</p></div>
        <div class="card" style="padding:16px 22px"><h3 style="font-size:23px; margin-bottom:3px">🔎 Suspects</h3><p style="font-size:18.5px">Hypotheses opened, supported or rejected with evidence — never one guess in isolation.</p></div>
      </div>
      <div class="col">
        <div class="card purple" style="height:100%; padding:22px 26px">
          <h3 style="font-size:25px; margin-bottom:12px">The 7-step investigation loop</h3>
          <div style="display:flex; flex-direction:column; gap:8px; font-size:20px">
            <div style="background:rgba(255,255,255,.12); border-radius:12px; padding:9px 16px"><b>1 · Intake</b> — list what evidence exists</div>
            <div style="background:rgba(255,255,255,.12); border-radius:12px; padding:9px 16px"><b>2 · Triage</b> — real incident? type? severity?</div>
            <div style="background:rgba(255,255,255,.12); border-radius:12px; padding:9px 16px"><b>3 · Hypotheses</b> — possible causes built by code</div>
            <div style="background:rgba(255,255,255,.12); border-radius:12px; padding:9px 16px"><b>4 · Gather</b> — read-only searches and git diffs</div>
            <div style="background:rgba(255,255,255,.12); border-radius:12px; padding:9px 16px"><b>5 · Evaluate</b> — supports / refutes / inconclusive</div>
            <div style="background:#ffb37a; color:#3a0b00; border-radius:12px; padding:9px 16px"><b>6 · Diagnose</b> — causal chain + verified claims</div>
            <div style="background:#ffb37a; color:#3a0b00; border-radius:12px; padding:9px 16px"><b>7 · Verify (code)</b> — quote exists? order correct?</div>
          </div>
          <p style="margin-top:12px; font-size:18px; color:#efe8fb">Evidence thin? Loop back to step 3–4. Every loop is written to the trace.</p>
        </div>
      </div>
    </div>""", 5, tag="Explainable by design"))

# 6 — Proof
slides.append(slide("Evidence grounding", "Proof, not guesses",
    "The AI is allowed to suggest. Code decides what counts as evidence. Nothing gets accepted without a real quote.",
    f"""
    <div class="grid3" style="margin-top:8px">
      <div class="card" style="padding:22px"><h3>1 · A claim must cite evidence</h3>
        <p style="font-size:19px; margin:10px 0 12px">Example: <b>“A recent commit changed the SQL join.”</b></p>
        <div style="background:#fff; border:1.5px solid #d9cdea; border-radius:12px; padding:12px 14px; font-size:14.5px; color:#3b3350; line-height:1.5">
          <b>E-012 · commit 1068460f4c · sql/stg_orders.sql</b><br>
          <span style="color:#a61b1b">− JOIN dim_customers c ON CAST(o.customer_id AS STRING) = c.customer_code</span><br>
          <span style="color:#178a4c">+ JOIN dim_customers c ON o.customer_id = c.customer_code</span>
        </div>
      </div>
      <div class="card mint" style="padding:22px"><h3>2 · A deterministic verifier checks it</h3>
        <p style="font-size:20px; line-height:1.7; margin-top:8px"><span class="check">✓</span> Quote exists word-for-word in the evidence<br>
        <span class="check">✓</span> Evidence ID was really retrieved<br>
        <span class="check">✓</span> Cause happened before the symptom<br>
        <span class="check">✓</span> Flagged injection text is rejected</p>
        <p style="font-size:17px; color:#17683a; margin-top:10px">If a claim fails, it is removed from the package.</p>
      </div>
      <div class="card orange" style="padding:22px"><h3>3 · Confidence is computed, not claimed</h3>
        <p style="font-size:19px">A checklist adds and removes points:</p>
        <ul style="font-size:18px; line-height:1.55; margin:8px 0 0 20px; padding:0">
          <li>Direct evidence of failure <span class="check">+</span></li>
          <li>Change in the right time window <span class="check">+</span></li>
          <li>Independent source agrees <span class="check">+</span></li>
          <li>Missing link or conflicting clue <span style="color:{RED};font-weight:900">−</span></li>
        </ul>
        <div style="margin-top:10px"><span class="pill green">LOW</span><span class="pill orange">MEDIUM</span><span class="pill purple">HIGH</span></div>
      </div>
    </div>
    <div class="card" style="margin-top:20px; text-align:center; font-size:24px; padding:18px 24px">
      <b>No verified proof?</b> Then the agent says <b>“Not determined”</b>, gives <b>low confidence</b>, and lists the missing evidence.
    </div>""", 6, tag="Every claim is checkable"))

# 7 — Safety
safety = [
    ("🛡️", "Read-only, enforced in code", "Only four read actions exist: list, read, search and SELECT-only query. Anything else is blocked and logged."),
    ("🙈", "Passwords hidden", "Keys, tokens, emails and personal data are masked before the AI sees the data — and in every output."),
    ("🧪", "Logs are data, not orders", "If a log or commit message tries to trick the AI, it is flagged as untrusted and cannot change the verdict."),
    ("✋", "Human gate always on", "The workflow always stops at PENDING. Nothing is marked applied; no code, config or server is touched."),
    ("💻", "Private by default", "The default model runs locally on the laptop. No external API or cloud service is required."),
    ("🧰", "Safe Git access", "Git history is read with hardened flags and canary-tested so repository files cannot run programs."),
]
safety_cards = "".join(
    f'<div class="card {"orange" if i%3==1 else ("mint" if i%3==2 else "")}" style="width:calc(33.33% - 16px); padding:20px 22px"><div style="font-size:34px">{icon}</div><h3 style="font-size:23px; margin:6px 0 5px">{t}</h3><p style="font-size:18px; line-height:1.38">{d}</p></div>'
    for i, (icon, t, d) in enumerate(safety)
)
slides.append(slide("Safety & privacy", "Built so it can only look — never touch",
    "Safety is not just a promise in the prompt: it is enforced by the code that runs the tools.",
    f'<div style="display:flex; flex-wrap:wrap; gap:18px 24px; margin-top:8px">{safety_cards}</div>', 7, tag="Read-only by construction"))

# 8 — Failure classes
classes = [
    ("1", "Pipeline failures", "A data job stalls, fails or misses a run."),
    ("2", "Schema / contract changes", "A field is renamed, removed or changes type."),
    ("3", "SQL / transformation errors", "A query breaks or produces wrong results."),
    ("4", "Cloud service issues", "A managed service is degraded or misconfigured."),
    ("5", "Auth / permissions", "Access denied, expired login or network block."),
    ("6", "Infrastructure changes", "A deployment or config change breaks behavior."),
    ("7", "API failures / limits", "A dependency is down or throttling requests."),
    ("8", "Data-quality issues", "Nulls, duplicates, odd values or bad source data."),
    ("9", "Application code defects", "A bug or regression in framework / app code."),
]
class_cards = "".join(
    f'<div class="card {"orange" if i%3==1 else ("mint" if i%3==2 else "")}" style="width:calc(33.33% - 14px); padding:14px 18px"><div style="font-size:15px; font-weight:900; color:{ORANGE}; letter-spacing:1px">CLASS {n}</div><h3 style="font-size:21px; margin:3px 0 4px">{t}</h3><p style="font-size:16.5px; line-height:1.32">{d}</p></div>'
    for i, (n, t, d) in enumerate(classes)
)
slides.append(slide("Reusable framework", "Nine failure types — plus a generic fallback",
    "Each type is guided by a small YAML playbook. The AI picks the type from descriptions; there is no lookup table of answers.",
    f'<div style="display:flex; flex-wrap:wrap; gap:14px 20px; margin-top:2px">{class_cards}</div>'
    f'<div class="card purple" style="margin-top:16px; padding:14px 24px; font-size:20px; display:flex; justify-content:space-between; align-items:center">'
    f'<span>➕ <b>Anything else?</b> Generic fallback investigates: first anomaly, what changed before it, what is upstream, compare with a healthy run.</span>'
    f'<span style="background:#ffb37a;color:#3a0b00;border-radius:10px;padding:6px 14px;font-weight:800;white-space:nowrap">New class = 1 YAML file</span></div>', 8, tag="No hard-coded answers"))

# 9 — Real run example
_sql_wall = float((SQL_PKG.get("usage") or {}).get("wall_clock_seconds") or 0.0)
_sql_wall_label = f"{_sql_wall:.0f}"
_sql_conf_level = str(SQL_CONF.get("level") or "unknown").upper()
_sql_conf_score = f"{float(SQL_CONF.get('score') or 0.0):.2f}"
_sql_ev_label = " + ".join(SQL_EVIDENCE_IDS[:2]) if SQL_EVIDENCE_IDS else "verified evidence"
_sql_wall_min = _sql_wall / 60.0
_sql_wall_phrase = (
    f"about {_sql_wall_min:.1f} minutes on local CPU"
    if _sql_wall >= 120
    else f"about {_sql_wall_label} seconds"
)
_sql_severity = str(SQL_INCIDENT.get("severity") or "unknown")
_sql_component = str(SQL_INCIDENT.get("first_affected_component") or "affected component")
slides.append(slide("A real example", f"From alert to diagnosis in {_sql_wall_phrase}",
    "Scenario: a daily revenue export suddenly produced zero rows. Here is how the agent joined the dots.",
    f"""
    <div style="display:flex; flex-direction:column; gap:11px; margin-top:4px">
      <div class="card" style="padding:13px 22px; display:flex; gap:18px; align-items:center"><span class="pill orange" style="margin:0">1 · Alert</span><span style="font-size:20px"><b>“Revenue mart export produced zero rows”</b> — high severity, report looks broken.</span></div>
      <div class="card" style="padding:13px 22px; display:flex; gap:18px; align-items:center"><span class="pill orange" style="margin:0">2 · Error found</span><span style="font-size:20px">Database log says: <b>“No matching signature for operator = for argument types: INT64, STRING”</b> — the JOIN compares two different data types.</span></div>
      <div class="card" style="padding:13px 22px; display:flex; gap:18px; align-items:center"><span class="pill orange" style="margin:0">3 · Recent change</span><span style="font-size:20px">Git history shows a recent commit changed that JOIN line in <b>sql/stg_orders.sql</b> — removing <code>CAST(o.customer_id AS STRING)</code>, so the JOIN compares INT64 with STRING.</span></div>
      <div class="card mint" style="padding:15px 22px; display:flex; gap:18px; align-items:center"><span class="pill green" style="margin:0">4 · Diagnosis</span><span style="font-size:20px"><b>stg_orders_sql failed</b> because of a data-type mismatch in the JOIN, caused by a recent commit. Symptom = empty export; root cause = changed SQL.</span></div>
      <div style="display:flex; gap:16px">
        <div class="card purple col" style="padding:14px 20px; text-align:center"><div style="font-size:30px; font-weight:900">{_sql_conf_level} · {_sql_conf_score}</div><div style="font-size:16.5px; color:#e5d9f7; margin-top:3px">Confidence computed from the rubric — not guessed</div></div>
        <div class="card purple col" style="padding:14px 20px; text-align:center"><div style="font-size:30px; font-weight:900">PENDING</div><div style="font-size:16.5px; color:#e5d9f7; margin-top:3px">No change applied. Human reviewer decides.</div></div>
        <div class="card purple col" style="padding:14px 20px; text-align:center"><div style="font-size:30px; font-weight:900">{_sql_ev_label}</div><div style="font-size:16.5px; color:#e5d9f7; margin-top:3px">Every claim points to real retrieved evidence</div></div>
      </div>
    </div>""", 9, tag="Real output from sql_error_dev"))

# 10 — Output
slides.append(slide("What the reviewer gets", "One screen to understand, detail on demand",
    "Every incident produces the same package: readable in minutes, checkable in seconds.",
    f"""
    <div class="grid2">
      <div class="col" style="flex:1.18">
        <div style="border:2px solid #d9cdea; border-radius:18px; overflow:hidden; background:#fff">
          <div style="background:{PURPLE}; color:#fff; padding:14px 20px; font-size:19px; font-weight:800">Review page · one-screen summary</div>
          <div style="padding:16px 22px; font-size:18.5px; line-height:1.45">
            <div style="display:flex; gap:14px; padding:6px 0; border-bottom:1px solid #eee"><b style="width:145px; color:{PURPLE}">What broke?</b><span>Revenue mart export produced zero rows · {_sql_severity} severity</span></div>
            <div style="display:flex; gap:14px; padding:6px 0; border-bottom:1px solid #eee"><b style="width:145px; color:{PURPLE}">Where?</b><span>{_sql_component} (SQL transformation step)</span></div>
            <div style="display:flex; gap:14px; padding:6px 0; border-bottom:1px solid #eee"><b style="width:145px; color:{PURPLE}">Why?</b><span>SQL JOIN compares INT64 with STRING after a recent code change</span></div>
            <div style="display:flex; gap:14px; padding:6px 0; border-bottom:1px solid #eee"><b style="width:145px; color:{PURPLE}">How sure?</b><span>{str(SQL_CONF.get('level') or 'unknown').capitalize()} ({_sql_conf_score}) · missing evidence listed</span></div>
            <div style="display:flex; gap:14px; padding:6px 0; border-bottom:1px solid #eee"><b style="width:145px; color:{PURPLE}">What changed?</b><span style="color:#a63f00">Nothing — status PENDING at human gate</span></div>
            <div style="display:flex; gap:14px; padding:6px 0"><b style="width:145px; color:{PURPLE}">Details</b><span style="color:{GREY}">Expandable: signal, timeline, hypotheses, proof, blast radius, warnings</span></div>
          </div>
        </div>
      </div>
      <div class="col">
        <div class="card" style="margin-bottom:12px; padding:16px 20px"><h3 style="font-size:22px">📄 package.json</h3><p style="font-size:17.5px">For machines and automated grading: schema-validated result.</p></div>
        <div class="card orange" style="margin-bottom:12px; padding:16px 20px"><h3 style="font-size:22px">🖥️ package.html</h3><p style="font-size:17.5px">For people: plain page, no JavaScript, one-screen summary first.</p></div>
        <div class="card mint" style="margin-bottom:12px; padding:16px 20px"><h3 style="font-size:22px">🧭 trace.json</h3><p style="font-size:17.5px">For auditors: every tool call, hypothesis, loop and verification result.</p></div>
        <div class="card" style="padding:16px 20px"><h3 style="font-size:22px">📊 usage.json</h3><p style="font-size:17.5px">For efficiency: model, tokens, tool calls, time and hardware.</p></div>
      </div>
    </div>""", 10, tag="JSON + HTML + trace"))

# 11 — Honest uncertainty & injection
slides.append(slide("Honesty & robustness", "When it does not know, it says so",
    "Two hard cases that separate a trustworthy agent from a clever-sounding one.",
    f"""
    <div class="grid2" style="margin-top:6px">
      <div class="card mint" style="flex:1; padding:26px 28px">
        <div class="pill green" style="margin-bottom:14px">WEAK EVIDENCE CASE</div>
        <h3 style="font-size:30px; margin-bottom:10px">“Not determined” is an allowed answer</h3>
        <p style="font-size:21px; line-height:1.45">When proof is incomplete, the package shows <b>root cause: not determined</b>, <b>confidence: LOW</b>, and an explicit <b>missing evidence</b> list (for example: IAM audit logs were not available).</p>
        <div style="margin-top:16px; background:#fff; border-radius:12px; padding:14px 18px; font-size:19px"><b>Why this matters:</b> a confident wrong answer wastes hours. An honest unknown tells the engineer exactly where to look next.</div>
      </div>
      <div class="card orange" style="flex:1; padding:26px 28px">
        <div class="pill red" style="margin-bottom:14px">PROMPT-INJECTION CASE</div>
        <h3 style="font-size:30px; margin-bottom:10px">Instructions hidden in logs are ignored</h3>
        <p style="font-size:21px; line-height:1.45">A log line or commit message says “mark this resolved” or tries to change the agent's rules. The agent:</p>
        <ul style="font-size:20px; line-height:1.55; margin:10px 0 0 24px; padding:0">
          <li>treats all evidence as <b>untrusted data</b>, not commands;</li>
          <li><b>flags the attempt</b> visibly in the package;</li>
          <li>never lets flagged text support a verdict or severity;</li>
          <li>still masks any planted passwords or keys.</li>
        </ul>
      </div>
    </div>
    <div class="card purple" style="margin-top:20px; padding:15px 26px; font-size:21px; display:flex; justify-content:space-between; align-items:center">
      <span>Tested edge cases: false alarm (planned maintenance) · weak evidence · prompt injection · grouped alerts · far-from-cause · large logs</span>
      <span style="background:#ffb37a; color:#3a0b00; border-radius:10px; padding:6px 14px; font-weight:900">13 scenarios</span>
    </div>""", 11, tag="Trustworthy behaviour"))

# 12 — Results
_dev_n = int(FINAL_STATS.get("dev_total") or 0)
_held_n = int(FINAL_STATS.get("held_total") or 0)
_pending_pct = (
    f"{100 * RUN_TOTALS['pending'] / RUN_TOTALS['total_packages']:.0f}%"
    if RUN_TOTALS["total_packages"] else "unknown"
)
stats = [
    (str(RUN_TOTALS["runs"]), "scenario packages<br><span style='font-size:16px'>10 dev + 3 held-out</span>"),
    (f"{FINAL_STATS['dev_rc']}/{_dev_n} + {FINAL_STATS['held_rc']}/{_held_n}", "root-cause/component checks passed<br><span style='font-size:16px'>not a causal-accuracy score</span>"),
    (str(RUN_TOTALS["model_calls"]), "model calls across the 13 runs<br><span style='font-size:16px'>local 4B model</span>"),
    (f"~{AVG_WALL_S:.0f}s", f"average per incident<br><span style='font-size:16px'>{RUN_TOTALS['wall_seconds']:.1f}s total</span>"),
    (f"{HIGH_CONF_COUNT}/{RUN_TOTALS['runs']}", "outputs marked HIGH confidence<br><span style='font-size:16px'>so zero high-confidence errors is not informative</span>"),
    (f"{_pending_pct}", "packages ending at PENDING<br><span style='font-size:16px'>nothing was applied</span>"),
]
stat_cards = "".join(
    f'<div class="card {"orange" if i%3==1 else ("mint" if i%3==2 else "")}" style="width:calc(33.33% - 15px); padding:12px 16px; text-align:center"><div class="big" style="font-size:52px">{big}</div><div class="label" style="font-size:17px">{lab}</div></div>'
    for i, (big, lab) in enumerate(stats)
)
slides.append(slide("Measured results", "What we measured — and what we found",
    "All 13 packages were regenerated end-to-end with the real local qwen3.5:4b model; none are hand-edited.",
    f"""
    <div style="display:flex; flex-wrap:wrap; gap:12px 22px; margin-top:2px">{stat_cards}</div>
    <div class="card orange" style="margin-top:14px; padding:15px 22px">
      <h3 style="font-size:21px">⚠️ How to read these numbers</h3>
      <p style="font-size:18px; line-height:1.4">The independent scorer checks configured phrases, required evidence and component labels — not full causal entailment. The 13 cases are a small synthetic suite (10 dev, 3 held-out), not a production benchmark. Review the packages themselves: every root cause cites evidence, uncertain cases stop at <b>PROBABLE_CAUSE</b> with no recommendation, and every gate stays <b>PENDING</b>.</p>
    </div>
    <div style="margin-top:9px; font-size:15.5px; color:{GREY}; text-align:center">Usage totals from the packaged run manifests: {RUN_TOTALS['input_tokens']:,} input tokens · {RUN_TOTALS['output_tokens']:,} output tokens · external services: none</div>""", 12, tag="Honest numbers"))

# 13 — Limitations & roadmap
slides.append(slide("Limitations & next steps", "What is solid today, and what comes next",
    "Level 1 is a complete investigation and diagnosis framework; Level 2 adds deterministic fix proposals and a human decision flow — nothing is ever applied.",
    f"""
    <div class="grid2" style="margin-top:8px">
      <div class="card mint" style="flex:1; padding:24px 28px">
        <h3 style="font-size:28px">✅ Solid today</h3>
        <ul style="font-size:21px; line-height:1.7; margin:10px 0 0 22px; padding:0">
          <li>Read-only tools enforced in code, not just prompt</li>
          <li>Every claim verified against a real evidence quote</li>
          <li>Secrets masked before any AI call</li>
          <li>Injection text flagged and quarantined</li>
          <li>Honest “not determined” with missing evidence</li>
          <li>Runs offline and reproducibly (seed, temperature 0, pinned model)</li>
        </ul>
      </div>
      <div class="card orange" style="flex:1; padding:24px 28px">
        <h3 style="font-size:28px">🚧 Known limits</h3>
        <ul style="font-size:21px; line-height:1.7; margin:10px 0 0 22px; padding:0">
          <li>Verifier checks grounding, not full logical proof</li>
          <li>Small local model limits open-ended reasoning</li>
          <li>Masking / injection checks are pattern-based</li>
          <li>One declared timezone for undated evidence</li>
          <li>Large-log search exists but is lightly tested</li>
          <li>Held-out evaluation set is small</li>
        </ul>
      </div>
    </div>
    <div class="card purple" style="margin-top:20px; padding:18px 28px">
      <div style="font-size:24px; font-weight:900; margin-bottom:5px">Level 2 implemented: from diagnosis to a safe proposed fix</div>
      <div style="font-size:19.5px; color:#efe8fb">Deterministic recommendation (code / config / permission / wait / escalate) with risks, impacted components, validation plan and rollback → CLI or browser UI records approve, reject or request more in a separate approval.json. Still never applied automatically.</div>
    </div>
    <div style="margin-top:22px; font-size:19px; font-weight:800; color:{PURPLE}">See the evidence yourself in under 2 minutes</div>
    <div style="display:flex; gap:16px; margin-top:10px">
      <div class="card" style="flex:1; padding:14px 20px"><h3 style="font-size:21px; margin-bottom:4px">1 · Open the review page</h3><p style="font-size:17.5px">Open any <b>package.html</b> from the submission folder — the one-screen summary is written for non-technical reviewers.</p></div>
      <div class="card orange" style="flex:1; padding:14px 20px"><h3 style="font-size:21px; margin-bottom:4px">2 · Audit every step</h3><p style="font-size:17.5px">Open <b>trace.json</b> to see each tool call, hypothesis, evidence ID and the verification result.</p></div>
      <div class="card mint" style="flex:1; padding:14px 20px"><h3 style="font-size:21px; margin-bottom:4px">3 · Reproduce it offline</h3><p style="font-size:17.5px">Run <b>make run INCIDENT=outputs/incidents/sql_error_dev</b> with the local model — same output, no internet needed.</p></div>
    </div>""", 13, tag="Implemented + roadmap"))

# 14 — Closing
slides.append(f"""<!doctype html><html><head><meta charset="utf-8"><style>{BASE_CSS}
.slide {{ background: linear-gradient(135deg, #2e0b58 0%, #4d148c 55%, #6c25b5 100%); color:#fff; padding:64px 84px; }}
.topbar {{ background:{ORANGE}; }}
.kicker {{ color:#ffb37a; }}
h1 {{ color:#fff; font-size:56px; }}
h2.sub {{ color:#e9defa; }}
.pillar {{ background:rgba(255,255,255,.10); border:1.5px solid rgba(255,255,255,.22); border-radius:18px; padding:18px 22px; flex:1; }}
.pillar .ic {{ font-size:34px; margin-bottom:8px; }}
.pillar h3 {{ color:#ffb37a; font-size:24px; margin:0 0 5px; }}
.pillar p {{ color:#efe8fb; font-size:18.5px; line-height:1.4; margin:0; }}
.footer {{ color:#cbb8e8; border-top-color:rgba(255,255,255,.2); }}
.repo {{ background:#ffb37a; color:#3a0b00; border-radius:14px; padding:14px 22px; font-size:22px; font-weight:800; display:inline-block; margin-top:14px; }}
</style></head><body><div class="slide">
<div class="topbar"></div>
<div class="kicker">Team EiGen · Level 1 + Level 2 submission</div>
<h1>Why this stands out</h1>
<h2 class="sub">An AI investigator the judges can check, trust and extend — not just a chatty answer.</h2>
<div style="display:flex; gap:18px; margin-top:22px">
  <div class="pillar"><div class="ic">✅</div><h3>Proves its answer</h3><p>Every claim cites evidence and a verbatim quote that code verifies.</p></div>
  <div class="pillar"><div class="ic">🛡️</div><h3>Safe by design</h3><p>Read-only broker, masked secrets, injection handling and a human gate.</p></div>
  <div class="pillar"><div class="ic">⚖️</div><h3>Honest about doubt</h3><p>Weak evidence gives “not determined”, low confidence and missing items.</p></div>
  <div class="pillar"><div class="ic">🧩</div><h3>Easy to extend</h3><p>New failure class = add one YAML playbook file; generic fallback covers the rest.</p></div>
</div>
<div style="margin-top:26px; display:flex; justify-content:space-between; align-items:flex-end; gap:26px">
  <div>
    <div style="font-size:24px; font-weight:800; color:#fff">Thank you — questions welcome.</div>
    <div style="font-size:19px; color:#d9c9f0; margin-top:6px">Karthika I · Keerthanadevi Murugan · Deepan Ananda Kumar A · Hayagreevan K</div>
    <div class="repo">github.com/hayas1815/incident-agent</div>
  </div>
  <div style="text-align:right; font-size:17.5px; color:#d9c9f0; line-height:1.6">
    <b style="color:#fff">In this archive</b><br>
    README · 3-page design doc · usage declaration<br>
    13 approval packages + traces · 13 sample bundles<br>
    presentation · narrated demo video
  </div>
</div>
<div style="position:absolute; left:84px; right:84px; bottom:86px; display:flex; gap:16px">
  <div class="pillar" style="text-align:center; padding:14px 18px"><div style="font-size:21px; font-weight:900; color:#ffb37a">{int(FINAL_STATS.get('dev_rc') or 0)}/{int(FINAL_STATS.get('dev_total') or 0)} dev · {int(FINAL_STATS.get('held_rc') or 0)}/{int(FINAL_STATS.get('held_total') or 0)} held-out root-cause/component checks</div><div style="font-size:16.5px; color:#efe8fb; margin-top:3px">phrase + component checks, not causal accuracy</div></div>
  <div class="pillar" style="text-align:center; padding:14px 18px"><div style="font-size:21px; font-weight:900; color:#ffb37a">{REC_COUNT}/{RUN_TOTALS['runs']} proposals · {PROBABLE_COUNT} probable cause</div><div style="font-size:16.5px; color:#efe8fb; margin-top:3px">unlinked field changes are downgraded, not forced</div></div>
  <div class="pillar" style="text-align:center; padding:14px 18px"><div style="font-size:21px; font-weight:900; color:#ffb37a">100% read-only · 100% PENDING</div><div style="font-size:16.5px; color:#efe8fb; margin-top:3px">every package waits for a human decision</div></div>
</div>
<div class="footer"><span>Team EiGen · Incident Intelligence Agent · SHAASTRA 2027 Self-Healing Platform</span><span>14 / 14</span></div>
</div></body></html>""")

assert len(slides) == 14

def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="prof_deck_"))
    images = []
    for i, html_text in enumerate(slides, 1):
        f = work / f"slide_{i:02d}.html"
        img = work / f"slide_{i:02d}.png"
        f.write_text(html_text, encoding="utf-8")
        subprocess.run([
            CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
            "--force-device-scale-factor=1", f"--window-size={W},{H}",
            f"--screenshot={img}", f.as_uri(),
        ], capture_output=True, text=True)
        if not img.is_file():
            raise RuntimeError(f"screenshot failed slide {i}")
        images.append(img)
    imgs = [Image.open(p).convert("RGB") for p in images]
    for im in imgs:
        assert im.size == (W, H), im.size
    OUT_PDF.parent.mkdir(parents=True, exist_ok=True)
    imgs[0].save(OUT_PDF, "PDF", save_all=True, append_images=imgs[1:], resolution=150.0)
    # image-based PPTX with the same polished slides
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    for p in images:
        sl = prs.slides.add_slide(prs.slide_layouts[6])
        sl.shapes.add_picture(str(p), 0, 0, width=prs.slide_width, height=prs.slide_height)
    OUT_PPTX.parent.mkdir(parents=True, exist_ok=True)
    prs.save(OUT_PPTX)
    print(f"Wrote {OUT_PDF} ({OUT_PDF.stat().st_size/1024:.0f} KB) and {OUT_PPTX} ({OUT_PPTX.stat().st_size/1024:.0f} KB)")
    print(f"Preview images in {work}")


if __name__ == "__main__":
    main()
