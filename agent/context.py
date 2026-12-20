"""Pure, deterministic triage context builder using the untrusted envelope."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent.intake import IntakeReport
from agent.ledger import EvidenceLedger
from agent.schemas import Evidence, Signal, TimelineEvent
from graph.dependency import DependencyGraph
from graph.timeline import ordering_caveats
from llm.types import estimate_tokens
from safety.envelope import UNTRUSTED_DATA_NOTICE, wrap_untrusted

DEFAULT_TOKEN_BUDGET = 6_000
DEFAULT_MAX_DIGEST_LINES = 150
_ERROR_LINE_RE = re.compile(r"\b(FATAL|CRITICAL|ERROR)\b")
_WARN_LINE_RE = re.compile(r"\bWARN(?:ING)?\b")
_SIGNAL_TOKEN_RE = re.compile(r"[A-Za-z0-9_.-]{3,}")
_MUTATING_ACTION_RE = re.compile(
    r"(?i)^(?:set|update|create|delete|remove|disable|enable|grant|revoke|patch|deploy|rename|alter|insert|restart|rotate)"
)


class TriageContext(BaseModel):
    """Enveloped prompt body and accounting metadata for triage."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    prompt_body: str
    digest_evidence_ids: tuple[str, ...]
    omitted_digest_ids: tuple[str, ...]
    full_text_evidence_ids: tuple[str, ...]
    estimated_tokens: int = Field(ge=0)
    ranking_note: str


def _signal_tokens(signals: Sequence[Signal]) -> set[str]:
    tokens: set[str] = set()
    for sig in signals:
        for tok in _SIGNAL_TOKEN_RE.findall(f"{sig.source} {sig.summary}"):
            low = tok.lower()
            if low not in {"the", "and", "for", "with", "from", "that", "this", "high", "low", "medium", "critical"}:
                tokens.add(low)
    return tokens


def _earliest_signal_ts(signals: Sequence[Signal]) -> datetime | None:
    times = [s.timestamp for s in signals if s.timestamp is not None]
    return min(times) if times else None


def _is_change_like(ev: Evidence) -> bool:
    if ev.kind in ("git_commit", "config"):
        return True
    action = ev.metadata.get("action")
    if isinstance(action, str) and _MUTATING_ACTION_RE.match(action.strip()):
        return True
    return False


def _relevance_key(
    ev: Evidence,
    *,
    earliest_ts: datetime | None,
    sig_tokens: set[str],
    flagged_ids: set[str],
) -> tuple[int, int, int, int, float, str]:
    text_low = ev.content.lower()
    comp = str(ev.metadata.get("component", "")).lower()
    ref_low = str(ev.metadata.get("reference", "")).lower()

    has_error = 0 if _ERROR_LINE_RE.search(ev.content) else 1
    has_warn = 0 if _WARN_LINE_RE.search(ev.content) else 1
    is_change = 0 if _is_change_like(ev) else 1
    comp_hit = (
        0
        if any(tok in comp or tok in ref_low or tok in text_low for tok in sig_tokens)
        else 1
    )
    if earliest_ts is not None and ev.timestamp is not None:
        dist = abs((earliest_ts - ev.timestamp).total_seconds())
    else:
        dist = float(10**9)

    # Prefer error/change/component matches, then closer in time, then deterministic ID.
    primary_score = (0 if (has_error == 0 or is_change == 0) else 1)
    return (primary_score, is_change, has_error, comp_hit + has_warn, dist, ev.id)


def _digest_line(ev: Evidence, flagged_ids: set[str]) -> str:
    ref = str(ev.metadata.get("reference", ""))
    comp = str(ev.metadata.get("component", "-"))
    levels = ev.metadata.get("levels")
    lvl_str = ",".join(str(x) for x in levels) if isinstance(levels, list) and levels else str(ev.metadata.get("severity", "-"))
    t_start = ev.metadata.get("first_timestamp") or (ev.timestamp.isoformat() if ev.timestamp else None)
    t_end = ev.metadata.get("last_timestamp") or t_start
    span = f"{t_start}..{t_end}" if t_start and t_end and t_start != t_end else (str(t_start) if t_start else "untimed")
    flag_tag = " [flagged]" if ev.id in flagged_ids else ""

    lines = [ln.strip() for ln in ev.content.splitlines() if ln.strip()]
    err_lines = [ln[:100] for ln in lines if _ERROR_LINE_RE.search(ln)][:2]
    preview = " / ".join(err_lines) if err_lines else (lines[0][:100] if lines else "")
    return f"{ev.id} | {ev.kind} | {ref} | {span} | {comp} | {lvl_str}{flag_tag} | {preview}"


def build_triage_context(
    signals: Sequence[Signal],
    ledger: EvidenceLedger,
    graph: DependencyGraph,
    timeline: Sequence[TimelineEvent],
    intake_report: IntakeReport,
    *,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
    max_digest_lines: int = DEFAULT_MAX_DIGEST_LINES,
) -> TriageContext:
    """Build a deterministic, fully enveloped triage prompt body from ledger evidence only."""
    evidence = ledger.all()
    flagged_ids = {f.evidence_id for f in ledger.injection_flags()}
    earliest_ts = _earliest_signal_ts(signals)
    sig_tokens = _signal_tokens(signals)

    if earliest_ts is None:
        ranking_note = "Signals lack timestamps; evidence ranked by error level and change type."
    else:
        ranking_note = f"Evidence ranked by error level, change type, component match, and proximity to {earliest_ts.isoformat()}."

    ranked = sorted(
        evidence,
        key=lambda ev: _relevance_key(
            ev,
            earliest_ts=earliest_ts,
            sig_tokens=sig_tokens,
            flagged_ids=flagged_ids,
        ),
    )

    sections: list[str] = [UNTRUSTED_DATA_NOTICE]

    # (a) Signals
    sig_lines = []
    for sig in signals:
        ts_str = sig.timestamp.isoformat() if sig.timestamp else "untimed"
        sig_lines.append(
            wrap_untrusted(
                sig.id,
                sig.source,
                f"[{ts_str}] ({sig.kind}) {sig.summary}",
            )
        )
    sections.append("## SIGNALS\n" + ("\n".join(sig_lines) if sig_lines else "(none)"))

    # Code-computed facts (derived strictly from ledger/graph/timeline/intake).
    fact_lines = [f"- Ranking: {ranking_note}"]
    if graph.warnings:
        fact_lines.append(f"- Graph warnings: {list(graph.warnings)}")
    caveats = ordering_caveats(evidence)
    if caveats:
        fact_lines.append(f"- Ordering caveats: {list(caveats)}")
    untimed_ids = sorted(ev.id for ev in evidence if ev.timestamp is None and not ev.metadata.get("first_timestamp"))
    if untimed_ids:
        fact_lines.append(f"- Untimed evidence IDs: {untimed_ids}")
    if flagged_ids:
        fact_lines.append(f"- Injection flag evidence IDs: {sorted(flagged_ids)}")
    if intake_report.deferred:
        fact_lines.append(
            f"- Deferred/partial files: {[d.path for d in intake_report.deferred]}"
        )
    if intake_report.unparsed:
        fact_lines.append(
            f"- Unparsed files: {[u.path for u in intake_report.unparsed]}"
        )

    for tok in sorted(sig_tokens):
        cands = graph.resolve(tok)
        if len(cands) == 1 and cands[0].reason in ("exact", "last_segment"):
            node = cands[0].node
            up = graph.upstream(node, depth=3)
            down = graph.downstream(node, depth=3)
            if up or down:
                fact_lines.append(f"- Graph for {node}: upstream={list(up)}, downstream={list(down)}")

    sections.append(
        "## FACTS\n" + wrap_untrusted("FACTS", "agent.context", "\n".join(fact_lines))
    )

    # (b) Evidence digest (capped at max_digest_lines)
    shown_digest = ranked[:max_digest_lines]
    omitted_digest = ranked[max_digest_lines:]
    digest_lines = [_digest_line(ev, flagged_ids) for ev in shown_digest]
    if omitted_digest:
        omitted_ids = [ev.id for ev in omitted_digest]
        digest_lines.append(f"{len(omitted_ids)} more items omitted: {', '.join(omitted_ids)}")
    digest_body = wrap_untrusted("DIGEST", "ledger", "\n".join(digest_lines))
    sections.append("## EVIDENCE DIGEST\n" + digest_body)

    # (c) Full text of highest-ranked evidence until token_budget is used.
    used_tokens = estimate_tokens("\n\n".join(sections))
    full_blocks: list[str] = []
    full_ids: list[str] = []
    for ev in ranked:
        block = wrap_untrusted(ev.id, ev.source, ev.content)
        cost = estimate_tokens(block) + 2
        if used_tokens + cost > token_budget:
            continue
        full_blocks.append(block)
        full_ids.append(ev.id)
        used_tokens += cost

    sections.append("## FULL EVIDENCE\n" + ("\n\n".join(full_blocks) if full_blocks else "(none)"))
    prompt_body = "\n\n".join(sections)

    return TriageContext(
        prompt_body=prompt_body,
        digest_evidence_ids=tuple(ev.id for ev in shown_digest),
        omitted_digest_ids=tuple(ev.id for ev in omitted_digest),
        full_text_evidence_ids=tuple(full_ids),
        estimated_tokens=estimate_tokens(prompt_body),
        ranking_note=ranking_note,
    )
