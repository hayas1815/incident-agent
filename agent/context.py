"""Pure, deterministic triage context builder with a hard total token budget."""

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
_MAX_DIGEST_LINE_CHARS = 240  # ~80 tokens
_MAX_FACT_LINE_CHARS = 200
_MAX_OMITTED_IDS = 20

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
            if low not in {
                "the",
                "and",
                "for",
                "with",
                "from",
                "that",
                "this",
                "high",
                "low",
                "medium",
                "critical",
            }:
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

    primary_score = 0 if (has_error == 0 or is_change == 0) else 1
    return (primary_score, is_change, has_error, comp_hit + has_warn, dist, ev.id)


def _cap_line(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 3] + "..."


def _digest_line(ev: Evidence, flagged_ids: set[str]) -> str:
    ref = str(ev.metadata.get("reference", ""))
    comp = str(ev.metadata.get("component", "-"))
    levels = ev.metadata.get("levels")
    lvl_str = (
        ",".join(str(x) for x in levels)
        if isinstance(levels, list) and levels
        else str(ev.metadata.get("severity", "-"))
    )
    t_start = ev.metadata.get("first_timestamp") or (
        ev.timestamp.isoformat() if ev.timestamp else None
    )
    t_end = ev.metadata.get("last_timestamp") or t_start
    span = (
        f"{t_start}..{t_end}"
        if t_start and t_end and t_start != t_end
        else (str(t_start) if t_start else "untimed")
    )
    flag_tag = " [flagged]" if ev.id in flagged_ids else ""

    lines = [ln.strip() for ln in ev.content.splitlines() if ln.strip()]
    err_lines = [ln[:100] for ln in lines if _ERROR_LINE_RE.search(ln)][:2]
    preview = " / ".join(err_lines) if err_lines else (lines[0][:100] if lines else "")
    full = f"{ev.id} | {ev.kind} | {ref} | {span} | {comp} | {lvl_str}{flag_tag} | {preview}"
    return _cap_line(full, _MAX_DIGEST_LINE_CHARS)


def _format_omitted_ids(omitted_ids: Sequence[str]) -> str:
    total = len(omitted_ids)
    shown = list(omitted_ids[:_MAX_OMITTED_IDS])
    extra = total - len(shown)
    suffix = f" and {extra} more" if extra > 0 else ""
    return f"{total} more items omitted: {', '.join(shown)}{suffix}"


def _fit_wrapped_lines(
    heading: str,
    envelope_id: str,
    envelope_source: str,
    lines: Sequence[str],
    budget_tokens: int,
    *,
    omitted_label: str = "more omitted",
) -> str:
    """Wrap ``lines`` in an untrusted envelope fitting within ``budget_tokens``."""
    if not lines:
        return f"{heading}\n(none)"

    selected: list[str] = []
    for idx, line in enumerate(lines):
        remaining = len(lines) - (idx + 1)
        marker = [f"... {remaining} {omitted_label}"] if remaining > 0 else []
        candidate = f"{heading}\n" + wrap_untrusted(
            envelope_id, envelope_source, "\n".join([*selected, line, *marker])
        )
        if estimate_tokens(candidate) <= budget_tokens:
            selected.append(line)
            continue
        break

    omitted = len(lines) - len(selected)
    if omitted > 0:
        body_lines = [*selected, f"... {omitted} {omitted_label}"]
    else:
        body_lines = selected
    return f"{heading}\n" + wrap_untrusted(
        envelope_id, envelope_source, "\n".join(body_lines)
    )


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
    """Build a deterministic, fully enveloped triage prompt body capped at ``token_budget``."""
    evidence = ledger.all()
    flagged_ids = {f.evidence_id for f in ledger.injection_flags()}
    earliest_ts = _earliest_signal_ts(signals)
    sig_tokens = _signal_tokens(signals)

    if earliest_ts is None:
        ranking_note = (
            "Signals lack timestamps; evidence ranked by error level and change type."
        )
    else:
        ranking_note = (
            "Evidence ranked by error level, change type, component match, "
            f"and proximity to {earliest_ts.isoformat()}."
        )

    ranked = sorted(
        evidence,
        key=lambda ev: _relevance_key(
            ev,
            earliest_ts=earliest_ts,
            sig_tokens=sig_tokens,
            flagged_ids=flagged_ids,
        ),
    )

    # Hard budget allocation across sections (after notice).
    notice_tokens = estimate_tokens(UNTRUSTED_DATA_NOTICE)
    usable = max(0, token_budget - notice_tokens - 16)
    sig_budget = int(usable * 0.10)
    facts_budget = int(usable * 0.15)
    digest_budget = int(usable * 0.35)

    # (a) Signals (<= 10% share, enveloped & truncated with marker if needed)
    sig_lines: list[str] = []
    for sig in signals:
        ts_str = sig.timestamp.isoformat() if sig.timestamp else "untimed"
        sig_lines.append(
            _cap_line(
                f"{sig.id} [{ts_str}] ({sig.kind}/{sig.source}) {sig.summary}",
                _MAX_FACT_LINE_CHARS,
            )
        )
    signals_section = _fit_wrapped_lines(
        "## SIGNALS", "SIGNALS", "signals", sig_lines, max(64, sig_budget)
    )

    # Code-computed facts (<= 15% share, capped per line and in total)
    fact_lines: list[str] = [_cap_line(f"- Ranking: {ranking_note}", _MAX_FACT_LINE_CHARS)]
    if graph.warnings:
        fact_lines.append(
            _cap_line(
                f"- Graph warnings ({len(graph.warnings)}): {'; '.join(graph.warnings[:3])}",
                _MAX_FACT_LINE_CHARS,
            )
        )
    change_ids = {ev.id for ev in evidence if _is_change_like(ev)}
    caveats = ordering_caveats(evidence, focus_ts=earliest_ts, focus_ids=change_ids)
    if caveats:
        for cav in caveats[:3]:
            fact_lines.append(_cap_line(f"- Caveat: {cav}", _MAX_FACT_LINE_CHARS))
        if len(caveats) > 3:
            fact_lines.append(f"- ... {len(caveats) - 3} more caveats omitted")
    untimed_ids = sorted(
        ev.id
        for ev in evidence
        if ev.timestamp is None and not ev.metadata.get("first_timestamp")
    )
    if untimed_ids:
        fact_lines.append(
            _cap_line(
                f"- Untimed evidence ({len(untimed_ids)}): {', '.join(untimed_ids[:_MAX_OMITTED_IDS])}",
                _MAX_FACT_LINE_CHARS,
            )
        )
    if flagged_ids:
        fact_lines.append(
            _cap_line(
                f"- Injection flag evidence IDs: {sorted(flagged_ids)[:_MAX_OMITTED_IDS]}",
                _MAX_FACT_LINE_CHARS,
            )
        )
    if intake_report.deferred:
        fact_lines.append(
            _cap_line(
                f"- Deferred/partial files ({len(intake_report.deferred)}): "
                f"{[d.path for d in intake_report.deferred[:5]]}",
                _MAX_FACT_LINE_CHARS,
            )
        )
    if intake_report.unparsed:
        fact_lines.append(
            _cap_line(
                f"- Unparsed files ({len(intake_report.unparsed)}): "
                f"{[u.path for u in intake_report.unparsed[:5]]}",
                _MAX_FACT_LINE_CHARS,
            )
        )
    for tok in sorted(sig_tokens):
        cands = graph.resolve(tok)
        if len(cands) == 1 and cands[0].reason in ("exact", "last_segment"):
            node = cands[0].node
            up = graph.upstream(node, depth=3)
            down = graph.downstream(node, depth=3)
            if up or down:
                fact_lines.append(
                    _cap_line(
                        f"- Graph {node}: up={list(up[:5])}, down={list(down[:5])}",
                        _MAX_FACT_LINE_CHARS,
                    )
                )
    facts_section = _fit_wrapped_lines(
        "## FACTS", "FACTS", "agent.context", fact_lines, max(64, facts_budget)
    )

    # (b) Evidence digest (<= 35% share and <= max_digest_lines)
    digest_candidates = ranked[:max_digest_lines]
    selected_digest_ev: list[Evidence] = []
    selected_digest_lines: list[str] = []
    for idx, ev in enumerate(digest_candidates):
        line = _digest_line(ev, flagged_ids)
        omitted_so_far = ranked[idx + 1 :]
        marker = [_format_omitted_ids([e.id for e in omitted_so_far])] if omitted_so_far else []
        cand_section = "## EVIDENCE DIGEST\n" + wrap_untrusted(
            "DIGEST",
            "ledger",
            "\n".join([*selected_digest_lines, line, *marker]),
        )
        if estimate_tokens(cand_section) <= max(64, digest_budget):
            selected_digest_ev.append(ev)
            selected_digest_lines.append(line)
            continue
        break

    omitted_digest = ranked[len(selected_digest_ev) :]
    if omitted_digest:
        selected_digest_lines.append(_format_omitted_ids([e.id for e in omitted_digest]))
    digest_section = "## EVIDENCE DIGEST\n" + wrap_untrusted(
        "DIGEST", "ledger", "\n".join(selected_digest_lines)
    )

    # (c) Full text gets the remainder, enforcing HARD total token_budget.
    # Source-diversity pass: include top-ranked item from each distinct kind
    # that has a timestamp or signal-token/component overlap.
    diversity_order: list[Evidence] = []
    seen_kinds: set[str] = set()
    for ev in ranked:
        if ev.kind in seen_kinds:
            continue
        text_low = ev.content.lower()
        comp_low = str(ev.metadata.get("component", "")).lower()
        ref_low = str(ev.metadata.get("reference", "")).lower()
        has_overlap = any(
            tok in comp_low or tok in ref_low or tok in text_low for tok in sig_tokens
        )
        has_ts = ev.timestamp is not None or bool(ev.metadata.get("first_timestamp"))
        if has_ts or has_overlap:
            seen_kinds.add(ev.kind)
            diversity_order.append(ev)

    full_order: list[Evidence] = []
    added_ids: set[str] = set()
    for ev in [*diversity_order, *ranked]:
        if ev.id not in added_ids:
            added_ids.add(ev.id)
            full_order.append(ev)

    prefix_sections = [UNTRUSTED_DATA_NOTICE, signals_section, facts_section, digest_section]
    full_header = "## FULL EVIDENCE\n"

    full_blocks: list[str] = []
    full_ids: list[str] = []
    for ev in full_order:
        block = wrap_untrusted(ev.id, ev.source, ev.content)
        candidate_full = "\n\n".join([*full_blocks, block])
        candidate_body = "\n\n".join([*prefix_sections, full_header + candidate_full])
        if estimate_tokens(candidate_body) <= token_budget:
            full_blocks.append(block)
            full_ids.append(ev.id)
            continue
        # Skip oversized item so smaller high-value items can still fit.
        continue

    full_section = full_header + ("\n\n".join(full_blocks) if full_blocks else "(none)")
    prompt_body = "\n\n".join([*prefix_sections, full_section])

    # Final hard-cap safety net if tiny budgets cannot fit even minimal headers.
    if estimate_tokens(prompt_body) > token_budget:
        prompt_body = "\n\n".join(
            [UNTRUSTED_DATA_NOTICE, signals_section, facts_section, digest_section]
        )

    return TriageContext(
        prompt_body=prompt_body,
        digest_evidence_ids=tuple(ev.id for ev in selected_digest_ev),
        omitted_digest_ids=tuple(ev.id for ev in omitted_digest),
        full_text_evidence_ids=tuple(full_ids),
        estimated_tokens=estimate_tokens(prompt_body),
        ranking_note=ranking_note,
    )
