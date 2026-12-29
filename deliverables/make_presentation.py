#!/usr/bin/env python3
"""Build Team EiGen Level 1 + Level 2 presentation (PPTX) from live outputs."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path


from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "deliverables" / "Team_EiGen_Presentation.pptx"

PURPLE = RGBColor(0x4D, 0x14, 0x8C)
ORANGE = RGBColor(0xFF, 0x66, 0x00)
DARK = RGBColor(0x1A, 0x1A, 0x2E)
GREY = RGBColor(0x55, 0x55, 0x66)
LIGHT = RGBColor(0xF4, 0xF1, 0xFA)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)

W, H = 13.333, 7.5


def add_slide(prs: Presentation):
    return prs.slides.add_slide(prs.slide_layouts[6])


def txbox(slide, x, y, w, h, text, size=18, color=DARK, bold=False, align=PP_ALIGN.LEFT, font="Calibri"):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = Inches(0.02)
    tf.margin_top = tf.margin_bottom = Inches(0.01)
    p = tf.paragraphs[0]
    p.alignment = align
    r = p.add_run()
    r.text = text
    r.font.size = Pt(size)
    r.font.color.rgb = color
    r.font.bold = bold
    r.font.name = font
    return tb


def add_bullets(slide, x, y, w, h, items, size=17, color=DARK, spacing=8):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    first = True
    for item in items:
        if isinstance(item, tuple):
            text, level = item
        else:
            text, level = item, 0
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        p.level = level
        p.space_after = Pt(spacing)
        r = p.add_run()
        r.text = ("• " if level == 0 else "– ") + text
        r.font.size = Pt(size if level == 0 else size - 2)
        r.font.color.rgb = color if level == 0 else GREY
        r.font.name = "Calibri"
        if level == 0:
            r.font.bold = False
    return tb


def header(slide, title, subtitle=None):
    bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(W), Inches(0.12))
    bar.fill.solid()
    bar.fill.fore_color.rgb = ORANGE
    bar.line.fill.background()
    txbox(slide, 0.55, 0.32, 12.2, 0.7, title, size=30, color=PURPLE, bold=True)
    if subtitle:
        txbox(slide, 0.57, 1.02, 12.2, 0.45, subtitle, size=15, color=GREY)
    txbox(slide, 0.55, 7.08, 9.5, 0.3, "Team EiGen · Incident Intelligence Agent · Level 1 + Level 2 Submission", size=10, color=GREY)
    txbox(slide, 11.3, 7.08, 1.5, 0.3, "SHAASTRA 2027", size=10, color=GREY, align=PP_ALIGN.RIGHT)


def card(slide, x, y, w, h, title, body, fill=LIGHT, title_color=PURPLE, body_size=14):
    box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    box.fill.solid()
    box.fill.fore_color.rgb = fill
    box.line.color.rgb = title_color
    box.line.width = Pt(1)
    box.adjustments[0] = 0.06
    txbox(slide, x + 0.18, y + 0.12, w - 0.36, 0.4, title, size=16, color=title_color, bold=True)
    txbox(slide, x + 0.18, y + 0.55, w - 0.36, h - 0.65, body, size=body_size, color=DARK)


def parse_score_file():
    """Prefer offline-computed final stats; fall back to score_final.txt."""
    stats = {"dev_checks": (0, 0), "held_checks": (0, 0), "dev_rc": 0, "dev_total": 0,
             "held_rc": 0, "held_total": 0, "wrong_high": 0}
    fs = ROOT / "outputs" / "final_stats.json"
    if fs.is_file():
        try:
            raw = json.loads(fs.read_text(encoding="utf-8"))
            raw["dev_checks"] = tuple(raw["dev_checks"])
            raw["held_checks"] = tuple(raw["held_checks"])
            return raw
        except Exception:
            pass
    p = ROOT / "outputs" / "score_final.txt"
    text = p.read_text(encoding="utf-8") if p.is_file() else ""
    split = None
    for line in text.splitlines():
        if line.startswith("=== dev"):
            split = "dev"
        elif line.startswith("=== held-out"):
            split = "held"
        m = re.search(r"checks=(\d+)/(\d+)\s+rc_ok=(\w+)", line)
        if m and split:
            c, t, rc = int(m.group(1)), int(m.group(2)), m.group(3) == "True"
            if split == "dev":
                stats["dev_checks"] = (stats["dev_checks"][0] + c, stats["dev_checks"][1] + t)
                stats["dev_total"] += 1
                stats["dev_rc"] += int(rc)
            else:
                stats["held_checks"] = (stats["held_checks"][0] + c, stats["held_checks"][1] + t)
                stats["held_total"] += 1
                stats["held_rc"] += int(rc)
        m = re.search(r"wrong answers with high confidence:\s*(\d+)", line)
        if m:
            stats["wrong_high"] += int(m.group(1))
    return stats


def collect_runs():
    runs = []
    rdir = ROOT / "outputs" / "runs"
    if not rdir.is_dir():
        return runs
    for d in sorted(rdir.iterdir()):
        if not d.is_dir():
            continue
        pkg_f = d / "package.json"
        usage_f = d / "usage.json"
        if not pkg_f.is_file():
            continue
        try:
            pkg = json.loads(pkg_f.read_text(encoding="utf-8"))
            usage = json.loads(usage_f.read_text(encoding="utf-8")) if usage_f.is_file() else {}
        except Exception:
            continue
        runs.append((d.name, pkg, usage))
    return runs


def main() -> None:
    runs = collect_runs()
    stats = parse_score_file()
    total_wall = sum(float((u.get("wall_clock_seconds") or u.get("wall_clock_s") or 0)) for _, _, u in runs)
    total_in = sum(int(u.get("input_tokens", 0)) for _, _, u in runs)
    total_out = sum(int(u.get("output_tokens", 0)) for _, _, u in runs)
    total_models = sum(int(u.get("model_calls", 0)) for _, _, u in runs)
    total_broker = sum(int(u.get("broker_calls_total", 0)) for _, _, u in runs)

    def uget(u, *keys):
        for k in keys:
            if k in u and isinstance(u[k], (int, float, str)):
                return u[k]
        # nested totals
        for v in u.values():
            if isinstance(v, dict):
                for k in keys:
                    if k in v and isinstance(v[k], (int, float)):
                        return v[k]
        return 0

    total_wall = sum(float(uget(u, "wall_clock_seconds", "wall_clock_s", "total_wall_clock_s")) for _, _, u in runs)
    total_in = sum(int(uget(u, "input_tokens", "total_input_tokens")) for _, _, u in runs)
    total_out = sum(int(uget(u, "output_tokens", "total_output_tokens")) for _, _, u in runs)
    total_models = sum(int(uget(u, "model_calls", "total_model_calls")) for _, _, u in runs)
    total_broker = sum(int(uget(u, "broker_calls_total", "total_broker_calls", "tool_calls_total", "tool_calls")) for _, _, u in runs)

    prs = Presentation()
    prs.slide_width = Inches(W)
    prs.slide_height = Inches(H)

    # 1. Title
    s = add_slide(prs)
    bg = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(W), Inches(H))
    bg.fill.solid(); bg.fill.fore_color.rgb = PURPLE; bg.line.fill.background()
    accent = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, Inches(5.35), Inches(W), Inches(0.12))
    accent.fill.solid(); accent.fill.fore_color.rgb = ORANGE; accent.line.fill.background()
    txbox(s, 0.8, 1.45, 11.7, 1.0, "Incident Intelligence Agent", size=48, color=WHITE, bold=True)
    txbox(s, 0.82, 2.55, 11.6, 0.8, "A read-only, evidence-grounded investigation framework for data-platform incidents", size=22, color=RGBColor(0xE8, 0xDF, 0xF7))
    txbox(s, 0.82, 3.7, 11.6, 0.5, "Level 1 + Level 2: Observe → Detect → Investigate → Diagnose → Recommend → Human Gate", size=18, color=ORANGE, bold=True)
    txbox(s, 0.82, 4.35, 11.6, 0.5, "Team EiGen · IITM FedEx SMART Center Hackathon · SHAASTRA 2027 Self-Healing Platform", size=15, color=WHITE)
    txbox(s, 0.82, 5.75, 11.6, 0.4, "Karthika I · Keerthanadevi Murugan · Deepan Ananda Kumar A · Hayagreevan K", size=15, color=WHITE)
    txbox(s, 0.82, 6.2, 11.6, 0.4, "github.com/hayas1815/incident-agent", size=14, color=RGBColor(0xE8, 0xDF, 0xF7))

    # 2. Problem & insight
    s = add_slide(prs)
    header(s, "The Problem", "Alerts fire downstream of the real cause; on-call engineers become detectives at night")
    add_bullets(s, 0.7, 1.55, 7.2, 4.9, [
        "Data platforms chain pipelines, ingestion, cloud services, configs and application code.",
        "An abnormal signal (stalled pipeline, stale table, zero-row report) usually fires several steps away from the underlying cause.",
        "Engineers manually correlate logs, metadata, lineage, git history, configuration and past incidents.",
        "Nine failure classes required: pipeline, schema/contract, SQL, cloud service, auth/permissions, infra/config, API, data quality, application code — plus unseen classes.",
        "Hard rules: read-only investigation, evidence grounding, no hard-coded answers, prompt-injection resilient, secrets masked, human approval gate.",
    ], size=16.5)
    card(s, 8.25, 1.55, 4.35, 2.15, "Our design principle",
         "Code decides what is looked at and what is accepted.\nThe model judges and words.\n\nNothing is trusted without a verbatim evidence check.", body_size=15)
    card(s, 8.25, 3.95, 4.35, 2.2, "What a reviewer gets",
         "JSON approval package + plain HTML page + reasoning trace + usage report.\n\nOne-screen summary first: what broke, why, confidence, what is missing.", body_size=15, fill=RGBColor(0xFF, 0xF2, 0xE6), title_color=ORANGE)

    # 3. Scope
    s = add_slide(prs)
    header(s, "What We Built (Level 1 + Level 2)", "Complete Observe → Detect → Investigate → Diagnose → Recommend → Human gate; nothing is applied")
    cols = [
        ("1 · Observe & Detect", "Read-only bundle intake\nSignal + alerts parsing\nFalse-alarm check\nFailure-class & severity\nFirst affected component"),
        ("2 · Investigate", "Code-built hypotheses\nPlaybook-guided gathers\nRead-only broker tools\nLiteral search, paged reads,\ngit diffs, run history\nRecorded loops"),
        ("3 · Diagnose", "Claims assembled by code\nVerbatim-quote verifier\nCausal chain & timeline\nDependency/blast radius\nRubric-based confidence\nMissing-evidence list"),
        ("4 · Recommend & Approve", "Level 2 deterministic recommendation\nPROPOSED_NOT_APPLIED\nRisks, validation, rollback\nMachine JSON + plain HTML + trace\napproval_gate = PENDING"),
    ]
    for i, (t, b) in enumerate(cols):
        card(s, 0.55 + i * 3.13, 1.6, 2.92, 4.85, t, b, body_size=13.5)

    # 4. Architecture
    s = add_slide(prs)
    header(s, "System Architecture", "Everything outside the agent is reachable only through the read-only broker")
    layers = [
        ("INPUT", "Incident bundle: logs · metadata · lineage · configs · audit · git repo · SQLite · past incidents", RGBColor(0xEE, 0xEA, 0xF7)),
        ("1 · SAFE INTAKE", "Content-sniffing adapters → whole-text masker → quarantine + injection scan → evidence ledger", RGBColor(0xE3, 0xDF, 0xF4)),
        ("2 · MEMORY", "Append-only evidence ledger (E-001…) · dependency graph · timeline · past-incident search", RGBColor(0xD8, 0xD2, 0xF0)),
        ("3 · INVESTIGATION LOOP", "Triage → Hypothesize → Gather → Evaluate → Diagnose → Verify (code) → Confidence → Recommend (Level 2)", RGBColor(0xCE, 0xC5, 0xEB)),
        ("4 · READ-ONLY BROKER", "list · read · search · query(SELECT-only via sqlglot) · hardened git source · every call audited", RGBColor(0xFF, 0xE0, 0xCC)),
    ]
    y = 1.55
    for title, body, fill in layers:
        box = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.7), Inches(y), Inches(11.95), Inches(0.78))
        box.fill.solid(); box.fill.fore_color.rgb = fill; box.line.color.rgb = PURPLE
        box.adjustments[0] = 0.1
        txbox(s, 0.95, y + 0.1, 2.7, 0.55, title, size=14, color=PURPLE, bold=True)
        txbox(s, 3.65, y + 0.14, 8.8, 0.55, body, size=13.5, color=DARK)
        y += 0.92
    txbox(s, 0.7, 6.2, 11.95, 0.6, "OUTPUT: package.json + package.html + trace.json + reasoning.md + usage.json   →   HUMAN GATE: PENDING (recommendation PROPOSED_NOT_APPLIED, never applied)",
          size=14, color=ORANGE, bold=True)

    # 5. Workflow
    s = add_slide(prs)
    header(s, "Agentic Workflow & Orchestration", "Code plans and constrains; one small local model judges each bounded question")
    items = [
        ("Intake (code)", "Inventory via broker; breadth-first up to 64 KiB/file, 1 MiB total, 30 recent commits; deferred files stay reachable by search/paged read."),
        ("Triage (1 model call)", "Real vs false alarm, failure class from playbook enum, severity + justification, first affected component; code supplies grouping and first-failure candidates."),
        ("Investigate (code-led)", "Up to 5 hypotheses from change candidates, upstream anomalies, playbook templates; fixed read-only gathers; model returns supports/refutes/inconclusive with evidence ID + quote."),
        ("Diagnose & verify", "Claims assembled by code from verified quotes; removed/added diff-line pair; wording guard rejects generic or invented identifiers; failing claims removed."),
        ("Confidence, recommendation & package", "Confidence computed by rubric (never model-stated), capped low without verified root cause; deterministic Level 2 recommendation when verified; JSON + HTML + trace + usage; gate PENDING."),
        ("Budgets", "900 s / incident · 10 investigation model calls · 40 broker calls · explicit context-overflow handling; partial low-confidence package instead of exception."),
    ]
    for i, (t, b) in enumerate(items):
        col = i % 2
        row = i // 2
        card(s, 0.6 + col * 6.2, 1.5 + row * 1.72, 5.95, 1.55, t, b, body_size=12.5)

    # 6. Evidence grounding
    s = add_slide(prs)
    header(s, "Evidence Grounding & Honest Uncertainty", "A confident wrong answer is worse than an honest uncertain one")
    add_bullets(s, 0.65, 1.5, 6.35, 4.9, [
        "Append-only evidence ledger with stable IDs; masked text, duplicates merged, empty results recorded.",
        "Every claim must cite an evidence ID and a verbatim quote that exists in the ledger.",
        "Verifier rejects fabricated/flagged quotes, low-specificity quotes, wrong span order, or invalid dependency direction.",
        "Claims are built by code from verified quotes; root-cause statement assembled by code from the claims.",
        "Confidence comes from a rubric: evidence quality, change in window, cause-before-effect, rejected alternatives, independent sources, missing links.",
        "No verified root cause ⇒ root_cause = null, low confidence, and an explicit missing-evidence list.",
    ], size=16)
    card(s, 7.3, 1.5, 5.35, 2.25, "RCA discipline",
         "Symptom (what was observed) and root cause (what actually broke) are separate fields.\nEvery causal link carries evidence IDs; unsupported links are marked unverified.", body_size=14)
    card(s, 7.3, 3.95, 5.35, 2.35, "Uncertainty & injection",
         "Flagged prompt-injection text is quarantined as data, shown in the package, and cannot support a verdict, false alarm, or severity.\nWeak evidence produces ‘not determined’ + what is missing.", body_size=14, fill=RGBColor(0xFF, 0xF2, 0xE6), title_color=ORANGE)

    # 7. Playbooks
    s = add_slide(prs)
    header(s, "Reusable Investigation Framework", "Playbooks are data, not code; unknown classes fall back generically")
    add_bullets(s, 0.65, 1.55, 6.5, 4.7, [
        "9 YAML playbooks + generic_fallback: failure class, typical symptoms, hypothesis templates, evidence checklist, confirm/reject criteria, confusable classes.",
        "Triage class enum is built dynamically from loaded playbooks — no keyword-to-class lookup table.",
        "Add a failure class without touching agent code: add one YAML file; optionally add one content-sniffing adapter (score, parse).",
        "A test loads a new playbook from a temp directory and proves it becomes selectable with no code change.",
        "Leak tests fail the build if scenario names or expected answers appear in playbooks/ or agent code.",
        "New evidence source = one adapter pair behind the same read-only broker interface.",
    ], size=16)
    table_rows = [
        ("#", "Failure class"),
        ("1", "Data pipeline failures"),
        ("2", "Schema / data-contract changes"),
        ("3", "SQL / transformation errors"),
        ("4", "GCP service degradation / misconfiguration"),
        ("5", "Authentication, permissions, connectivity"),
        ("6", "Infrastructure / configuration changes"),
        ("7", "API failures, rate limits, dependencies"),
        ("8", "Data quality / unexpected source data"),
        ("9", "Framework / application-code defects"),
        ("+", "Generic fallback for unseen classes"),
    ]
    tbl = s.shapes.add_table(len(table_rows), 2, Inches(7.55), Inches(1.55), Inches(5.15), Inches(4.75)).table
    tbl.columns[0].width = Inches(0.55)
    tbl.columns[1].width = Inches(4.6)
    for r, (a, b) in enumerate(table_rows):
        c0, c1 = tbl.cell(r, 0), tbl.cell(r, 1)
        c0.text = a; c1.text = b
        for c in (c0, c1):
            c.fill.solid()
            c.fill.fore_color.rgb = PURPLE if r == 0 else (LIGHT if r % 2 else WHITE)
            for p in c.text_frame.paragraphs:
                p.space_after = Pt(0)
                for run in p.runs:
                    run.font.size = Pt(11 if r else 12)
                    run.font.color.rgb = WHITE if r == 0 else DARK
                    run.font.bold = r == 0

    # 8. Data sources & broker
    s = add_slide(prs)
    header(s, "Data Sources, Input Format & Read-Only Broker", "Documented, extensible bundle format; one door to all evidence")
    card(s, 0.6, 1.55, 6.05, 2.3, "Incident bundle (documented in BUNDLE_FORMAT.md)",
         "Any mix of: manifest.json (optional timezone hint), signal.json / alerts/*.json / ticket.md / signal.txt; logs; JSON/JSONL; CSV; YAML/INI/.env; SQLite; git repo; lineage, audit logs and past incidents.", body_size=13.5)
    card(s, 0.6, 4.05, 6.05, 2.45, "Adapters & extensibility",
         "Content-sniffing parser pairs score(text) / parse(result) — folder names are hints only.\nUnsupported/binary files are listed, never silently dropped.\nThis submission ships file, SQLite and git sources; live cloud connectors are future work behind the same interface.", body_size=13.5)
    card(s, 6.9, 1.55, 5.8, 2.3, "Read-only broker (the only door)",
         "Four verbs only: list, read, search, query.\nUnknown verbs/arguments blocked before any source is touched and logged.\nSQL parsed with sqlglot; SELECT-only; fails closed.\nEvery call audited with masked arguments.", body_size=13.5, fill=RGBColor(0xFF, 0xF2, 0xE6), title_color=ORANGE)
    card(s, 6.9, 4.05, 5.8, 2.45, "Correlation",
         "Dependency graph built from lineage JSON, SQL context/added diff lines, task order (edge A→B: B depends on A).\nTimeline with chunk spans, timezone caveats and change candidates.\nUpstream/downstream tracing + blast radius feed triage, grouping and claims.", body_size=13.5)

    # 9. Security
    s = add_slide(prs)
    header(s, "Security & Operational Guardrails", "Read-only and prompt-injection resistance enforced structurally, not only by prompt")
    add_bullets(s, 0.65, 1.5, 6.3, 4.9, [
        "No write tool exists; model never chooses a tool, path, query or commit.",
        "SQL AST allowlist (SELECT only, fail closed); hardened git with cleared env, flag allowlists, no pager/textconv/fsmonitor.",
        "Canary tests plant repo config that would execute programs — the git source ignores it.",
        "Whole-text masking before chunking and in outputs: keys, tokens, credentials, emails, phones, card/ID numbers; idempotent and correlatable.",
        "Untrusted-data envelope around all evidence; injection heuristic flags suspicious text in package; flagged evidence cannot support verdicts.",
        "Governed model client: egress off by default, loopback-only default model, budget/token/context checks, final-request re-mask.",
        "Secret scan over all git-tracked files; expected answers live only under tests/expected; bundle guard refuses those roots.",
    ], size=14.5)
    card(s, 7.25, 1.55, 5.4, 2.25, "Read-only proof",
         "Any attempted write is blocked and logged in the broker audit trail.\nOutputs always show: recommendation status PROPOSED_NOT_APPLIED (or null) and approval_gate.decision = PENDING.", body_size=14)
    card(s, 7.25, 4.0, 5.4, 2.35, "Privacy by construction",
         "Masking happens before any model call; the model client re-masks and blocks on any difference.\nNo API key is stored in files, logs or manifests.\nExternal services used: none (local Ollama).", body_size=14, fill=RGBColor(0xFF, 0xF2, 0xE6), title_color=ORANGE)

    # 10. Results
    s = add_slide(prs)
    header(s, "Demonstrated Scenarios & Measured Results", "13 deterministic synthetic bundles: 10 dev + 3 held-out — pipeline, schema, SQL, auth/permissions, config, far-from-cause, grouped alerts, large logs, false alarm, weak evidence, prompt injection")
    dev_c, dev_t = stats["dev_checks"]
    held_c, held_t = stats["held_checks"]
    cards = [
        (f"{dev_c}/{dev_t}", "Dev checks passed"),
        (f"{held_c}/{held_t}", "Held-out checks passed"),
        (str(stats["wrong_high"]), "Wrong answers at high confidence"),
        (f"{total_wall:.0f}s", f"Total wall time across {len(runs)} runs"),
        (f"{total_models}", "Model calls (all runs)"),
        (f"{total_broker}", "Broker/tool calls (all runs)"),
    ]
    for i, (big, lab) in enumerate(cards):
        x = 0.55 + (i % 3) * 4.15
        y = 1.55 + (i // 3) * 1.35
        box = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(3.95), Inches(1.18))
        box.fill.solid(); box.fill.fore_color.rgb = LIGHT; box.line.color.rgb = PURPLE
        txbox(s, x + 0.15, y + 0.08, 3.65, 0.55, big, size=26, color=PURPLE, bold=True)
        txbox(s, x + 0.15, y + 0.68, 3.65, 0.4, lab, size=12.5, color=GREY)
    add_bullets(s, 0.65, 4.45, 7.4, 2.4, [
        "All 9 failure classes have YAML playbooks + generic fallback; 13 practice/held-out bundles exercise pipeline, schema, SQL, auth/permissions, config, far-from-cause, grouped alerts, large-log, false-alarm, weak-evidence and injection cases.",
        "Calibration: 0 wrong answers reported with high confidence in dev or held-out; weak-evidence case correctly says “not determined” with low confidence.",
        f"Usage totals: {total_in:,} input tokens, {total_out:,} output tokens, {total_models} model calls, {total_broker} broker calls, {total_wall:.0f}s wall time.",
        "Efficiency: audit trail records model, tokens, tool calls by phase, wall time and hardware.",
    ], size=14)
    card(s, 8.3, 4.45, 4.35, 2.25, "Honest report",
         f"Strict keyword-based root-cause checks pass {stats['dev_rc']}/{stats['dev_total']} dev and {stats['held_rc']}/{stats['held_total']} held-out; the {stats['held_total']} held-out scenarios are a small untuned sample. Known gap: 4B model reasoning; grounding is verified, logical entailment is not.", body_size=12.5, fill=RGBColor(0xFF, 0xF2, 0xE6), title_color=ORANGE)

    # 11. Output
    s = add_slide(prs)
    header(s, "Approval Package & Human Review Surface", "Machine-readable JSON and a plain, autoescaped HTML page — one screen summary first")
    add_bullets(s, 0.65, 1.5, 6.4, 4.9, [
        "package.json — schema-validated Package (pydantic, strict, documented in OUTPUT_SCHEMA.md + package.schema.json).",
        "package.html — self-contained plain HTML, no JavaScript; first screen: what broke, why, confidence, what is missing.",
        "Expandable detail: initial abnormal signal, timeline, causal chain, hypotheses opened/closed, evidence snippets, dependency map & blast radius.",
        "trace.json — every step, tool call, evidence ID, hypothesis decision, loop, verification result; ends with conclusion, confidence rubric and missing evidence.",
        "usage.json — model digest/version, seed, temperature, prompt hashes, tokens, tool calls by phase, wall time.",
        "Recommendation status is PROPOSED_NOT_APPLIED when root cause is verified and null otherwise; approval_gate.decision = PENDING: the agent stops at the human gate.",
    ], size=14.5)
    card(s, 7.35, 1.55, 5.3, 2.25, "Level 2 review surface",
         "Deterministic recommendation with risks, impacted components, validation and rollback (PROPOSED_NOT_APPLIED). CLI and local browser UI record approve / reject / request-more as a separate approval.json; no change is applied.", body_size=13.5)
    card(s, 7.35, 4.0, 5.3, 2.35, "Reproducible runs",
         "Temperature 0, fixed seed, pinned model tag & digest, prompt-template hashes recorded per run. Runs can be recorded and replayed; deterministic scenarios regenerate identically.", body_size=13.5, fill=RGBColor(0xFF, 0xF2, 0xE6), title_color=ORANGE)

    # 12. Limitations & future
    s = add_slide(prs)
    header(s, "Limitations, Assumptions & Next Steps", "Stated plainly, as the organizers ask")
    add_bullets(s, 0.65, 1.5, 6.3, 4.9, [
        "Verifier checks grounding (quote exists and is relevant), not logical entailment; a grounded wrong inference is still possible.",
        "Default model is a small local 4B model (qwen3.5:4b); open-ended multi-hop reasoning is limited by design of short constrained calls.",
        "Dev scenarios were partly used to tune generic rules; held-out set is small (3 scenarios) — results do not establish general accuracy.",
        "Masking and injection detection are pattern-based; structural controls (envelope, no model-chosen tools, verifier) are the primary defence.",
        "One declared timezone applies to un-zoned evidence; undated evidence cannot be ordered; binary/spreadsheets are reported unparsed.",
        "The synthetic large-log scenario exercises deferred-file search and paged reads; production multi-gigabyte logs and live cloud connectors remain future work.",
    ], size=14.5)
    card(s, 7.3, 1.55, 5.35, 2.25, "Level 2 (implemented)",
         "Deterministic remediation recommendation (PROPOSED_NOT_APPLIED) with risks, impacted components, validation plan and rollback. CLI + local browser UI record approve/reject/request-more in a separate approval.json; gate remains PENDING.", body_size=13.5)
    card(s, 7.3, 4.0, 5.35, 2.35, "Engineering roadmap",
         "Larger local model option behind the same GovernedClient; richer log paging/large-file retrieval; more held-out scenarios; optional read-only HTTP/cloud connectors behind the same broker interface.", body_size=13.5, fill=RGBColor(0xFF, 0xF2, 0xE6), title_color=ORANGE)

    # 13. Reproducibility / thank you
    s = add_slide(prs)
    header(s, "Reproducibility & Submission", "One-command setup and run on any incident bundle")
    add_bullets(s, 0.65, 1.55, 6.9, 4.6, [
        "Repo: github.com/hayas1815/incident-agent (public; full commit history from the hackathon).",
        "Setup: make setup && make test  (run the automated test suite).",
        "Run one incident: make run INCIDENT=outputs/incidents/sql_error_dev",
        "Regenerate all: make samples && make demo-all; build folder: make submission.",
        "Governed model config in config/llm.yaml: local Ollama default; any OpenAI-compatible endpoint via env-var key and explicit egress allowlist.",
        "Deliverables: README, technical design document (3 pages), usage declaration, sample incidents zip (no answers), generated outputs, reasoning traces, demo video.",
    ], size=14.5)
    card(s, 7.9, 1.55, 4.75, 2.25, "Independent evaluation",
         "Judges can supply their own bundle folder in the documented format; content-sniffing adapters require no per-incident code. Expected answers never enter the agent.", body_size=13.5)
    card(s, 7.9, 4.0, 4.75, 2.35, "Thank you",
         "Team EiGen\nKarthika I · Keerthanadevi Murugan · Deepan Ananda Kumar A · Hayagreevan K\n\nRead-only. Evidence-backed. Honest about uncertainty.", body_size=13.5, fill=RGBColor(0xFF, 0xF2, 0xE6), title_color=ORANGE)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    prs.save(OUT)
    print(f"Saved {OUT} ({len(prs.slides)} slides)")
    print(f"stats: {stats}, runs={len(runs)}, wall={total_wall:.1f}s, tokens={total_in}/{total_out}, models={total_models}, broker={total_broker}")


if __name__ == "__main__":
    main()
