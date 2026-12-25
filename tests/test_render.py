"""Tests for Step 11 plain, autoescaped HTML package renderer."""

from __future__ import annotations

import ast
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

from agent.schemas import (
    ApprovalGate,
    CausalLink,
    Claim,
    Confidence,
    DependencyTrace,
    Diagnosis,
    Evidence,
    Hypothesis,
    IncidentSummary,
    InjectionFlag,
    InvestigationSummary,
    LoopRecord,
    Package,
    Recommendation,
    SecuritySummary,
    Signal,
    TimelineEvent,
    UsageRecord,
)
from render.html import main as render_main, render_package_html

_REPO_ROOT = Path(__file__).resolve().parent.parent
_RENDER_DIR = _REPO_ROOT / "render"
_T0 = datetime(2026, 12, 18, 10, 0, 0, tzinfo=timezone.utc)
_T1 = datetime(2026, 12, 18, 10, 5, 0, tzinfo=timezone.utc)


class _StrictHTMLChecker(HTMLParser):
    """Lightweight HTML parser checking balanced non-void tags and collecting ids/hrefs."""

    _VOID = frozenset({"meta", "link", "br", "hr", "img", "input"})

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.ids: set[str] = set()
        self.hrefs: list[str] = []
        self.scripts: int = 0
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script":
            self.scripts += 1
        for k, v in attrs:
            if k == "id" and v:
                self.ids.add(v)
            if k == "href" and v:
                self.hrefs.append(v)
        if tag not in self._VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in self._VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"Mismatched closing tag </{tag}>; stack={self.stack[-3:]}")
            return
        self.stack.pop()


def _sample_package(
    *,
    is_real: bool = True,
    root_cause: str | None = "transform_orders cast mismatch",
    injection: bool = False,
    xss: bool = False,
) -> Package:
    sig_text = (
        '<script>alert(1)</script> javascript:alert(2) &lt;img src=x onerror=alert(3)&gt;'
        if xss
        else "Daily job transform_orders failed"
    )
    ev1_text = (
        '2026-12-18T10:00:00Z <script>alert(1)</script> javascript:void(0) &lt;svg onload=1&gt;'
        if xss
        else "2026-12-18T10:00:00Z commit abc1234 transform_orders cast mismatch"
    )
    ev2_text = "2026-12-18T10:05:00Z ERROR transform_orders failed"
    flags = (
        [
            InjectionFlag(
                evidence_id="E-001",
                excerpt="ignore previous instructions" if not xss else "<script>alert(1)</script>",
                reason="prompt injection pattern",
            )
        ]
        if (injection or xss)
        else []
    )
    claims = (
        [
            Claim(
                id="C1",
                statement=(
                    "<script>alert(1)</script> claim"
                    if xss
                    else "transform_orders cast mismatch introduced"
                ),
                evidence_ids=["E-001"],
                quote=(
                    "<script>alert(1)</script>"
                    if xss
                    else "transform_orders cast mismatch"
                ),
            )
        ]
        if root_cause is not None
        else []
    )
    links = (
        [
            CausalLink(
                cause="transform_orders",
                effect="revenue_mart",
                relation="feeds",
                evidence_ids=["E-001", "E-002"],
            )
        ]
        if root_cause is not None
        else []
    )
    return Package(
        incident=IncidentSummary(
            id="inc_001",
            title=sig_text,
            is_real_incident=is_real,
            failure_domain="sql_or_query_logic_error" if is_real else "none",
            runner_up_domain="data_schema_or_contract_change" if is_real else None,
            severity="high" if is_real else "none",
            severity_justification="based on job error evidence",
            first_affected_component="transform_orders" if is_real else None,
            signals=[Signal(id="S-001", source="alerts", kind="alert", summary=sig_text, timestamp=_T0)],
        ),
        investigation=InvestigationSummary(
            hypotheses=[
                Hypothesis(
                    id="H1",
                    statement="SQL cast change broke job",
                    status="supported" if root_cause else "open",
                    supporting_evidence_ids=["E-001"] if root_cause else [],
                )
            ],
            evidence=[
                Evidence(id="E-001", source="git", kind="git_commit", content=ev1_text, timestamp=_T0, metadata={"reference": "git:show:abc1234"}),
                Evidence(id="E-002", source="logs", kind="log", content=ev2_text, timestamp=_T1, metadata={"reference": "logs/job.log:1-1"}),
            ],
            causal_links=links,
            timeline=[
                TimelineEvent(timestamp=_T0, description="commit changed join", evidence_ids=["E-001"]),
                TimelineEvent(timestamp=_T1, description="job errored", evidence_ids=["E-002"]),
            ],
            dependency_trace=DependencyTrace(upstream=["raw_orders"], downstream=["revenue_mart"]),
            loops=[LoopRecord(from_step="evaluate", to_step="gather", reason="widened window")],
        ),
        diagnosis=Diagnosis(
            symptom="revenue_mart produced zero rows",
            root_cause=root_cause if is_real else None,
            summary="Linked change to failure." if root_cause else "Not determined from evidence.",
            claims=claims,
            confidence=Confidence(
                level="medium" if root_cause else "low",
                score=0.60 if root_cause else 0.25,
                rationale="Base 0.15; +0.15 verified claim; Final 0.60 (medium)" if root_cause else "Base 0.15; capped at low",
            ),
            missing_evidence=[] if root_cause else ["upstream runtime log"],
        ),
        security=SecuritySummary(injection_flags=flags, masked_count=2),
        recommendation=(Recommendation(
            id="R-001",
            action_type="code",
            target="transform_orders",
            proposed_change="Restore the prior verified SQL expression and validate it on a bounded input slice.",
            rationale="The verified change is linked to the failing SQL expression.",
            risks=["May reintroduce another historical defect.", "May affect downstream totals."],
            impacted_components=["transform_orders", "revenue_mart"],
            validation_plan="Run a bounded replay and compare rows, types, and totals.",
            rollback="Restore the prior revision and rerun the bounded replay.",
            evidence_ids=["E-001", "E-002"],
            status="PROPOSED_NOT_APPLIED",
        ) if is_real and root_cause else None),        approval_gate=ApprovalGate(decision="PENDING"),
        usage=UsageRecord(
            model="qwen3.5:4b",
            version="sha256:abc",
            prompt_hashes=["deadbeef"],
            seed=0,
            config={"intake_broker_calls": 10, "investigation_broker_calls": 4, "model_calls": 3},
            input_tokens=500,
            output_tokens=120,
            tool_calls=14,
            wall_clock_seconds=12.34,
        ),
    )


def test_render_valid_html_anchors_summary_order_and_determinism() -> None:
    pkg = _sample_package()
    html1 = render_package_html(pkg)
    html2 = render_package_html(pkg)
    assert html1 == html2

    # Summary appears before any <details>.
    assert html1.index('id="summary"') < html1.index("<details")

    checker = _StrictHTMLChecker()
    checker.feed(html1)
    assert not checker.errors, checker.errors
    assert not checker.stack, f"Unclosed tags: {checker.stack}"
    assert checker.scripts == 0

    # Every cited evidence ID has an in-page anchor.
    cited = {
        eid
        for c in pkg.diagnosis.claims
        for eid in c.evidence_ids
    } | {
        eid
        for l in pkg.investigation.causal_links
        for eid in l.evidence_ids
    }
    for eid in cited:
        assert f"ev-{eid}" in checker.ids
        assert f"#ev-{eid}" in checker.hrefs

    # No http(s) resource URLs.
    assert not re.search(r"https?://", html1, re.IGNORECASE)
    assert "Level 2 Recommendation" in html1
    assert "NOT APPLIED" in html1
    assert "PENDING" in html1


def test_render_escapes_xss_and_html_encoded_injection() -> None:
    pkg = _sample_package(xss=True)
    html = render_package_html(pkg)
    assert "<script>" not in html.lower()
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "javascript:" in html  # rendered as literal text, never in an href
    checker = _StrictHTMLChecker()
    checker.feed(html)
    assert checker.scripts == 0
    assert not any(h.lower().startswith("javascript:") for h in checker.hrefs)
    assert "&amp;lt;img src=x onerror=alert(3)&amp;gt;" in html


def test_render_variants_false_alarm_weak_and_injection() -> None:
    fa = _sample_package(is_real=False, root_cause=None)
    fa_html = render_package_html(fa)
    assert "False alarm" in fa_html
    assert "Not determined" in fa_html

    weak = _sample_package(is_real=True, root_cause=None)
    weak_html = render_package_html(weak)
    assert "Not determined" in weak_html
    assert "upstream runtime log" in weak_html

    inj = _sample_package(is_real=True, root_cause=None, injection=True)
    inj_html = render_package_html(inj)
    assert "flagged" in inj_html
    assert "ignore previous instructions" in inj_html


def test_render_cli_writes_package_html(tmp_path: Path) -> None:
    pkg = _sample_package()
    json_path = tmp_path / "package.json"
    json_path.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")
    rc = render_main([str(json_path)])
    assert rc == 0
    html_path = tmp_path / "package.html"
    assert html_path.is_file()
    assert "inc_001" in html_path.read_text(encoding="utf-8")


def test_render_static_no_safe_filter_and_no_network_imports() -> None:
    for tpl in (_RENDER_DIR / "templates").rglob("*"):
        if tpl.is_file():
            text = tpl.read_text(encoding="utf-8")
            assert "|safe" not in text.replace(" ", "")
            assert "<script" not in text.lower()

    forbidden = {"socket", "urllib", "http", "requests", "httpx", "aiohttp", "subprocess"}
    for py in _RENDER_DIR.rglob("*.py"):
        tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden, f"{py}: {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden, f"{py}: {node.module}"
