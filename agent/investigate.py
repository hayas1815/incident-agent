"""Bounded, grounded, read-only incident investigation loop (Step 9a/9b)."""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Annotated, Any, Callable, Literal, Sequence

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from adapters.semantics import (
    component_names,
    identifier_variants,
    is_anomaly_evidence,
    is_audit_evidence,
    is_change_evidence,
    is_failure_evidence,
    is_success_evidence,
    json_field_values,
)
from agent.bundle_guard import check_bundle_root, make_bundle_source
from agent.intake import IntakeReport
from agent.ledger import EvidenceLedger
from agent.playbooks import Playbook, load_playbooks
from agent.schemas import (
    DependencyTrace,
    Evidence,
    Hypothesis,
    LoopRecord,
    Signal,
    TimelineEvent,
)
from agent.triage import TriageResult, compute_first_failure_candidates
from broker.broker import AuditEntry, ReadOnlyBroker
from broker.git_source import GitReadOnlySource
from broker.sql_source import SqliteReadOnlySource
from broker.sources import (
    BlockedOperation,
    BudgetExceeded as BrokerBudgetExceeded,
    Clock,
    GitSourceError,
)
from graph.dependency import DependencyGraph, build_graph
from graph.timeline import (
    ChangeCandidate,
    build_timeline,
    change_candidates,
    ordering_caveats,
)
from llm.client import GovernedClient
from llm.prompting import load_prompt_template
from llm.types import (
    BudgetExceeded as LLMBudgetExceeded,
    ContextTooLarge,
    EgressBlocked,
    InvalidModelOutput,
    ModelMessage,
    ModelRequest,
    ProviderError,
)
from safety.envelope import UNTRUSTED_DATA_NOTICE, wrap_untrusted
from safety.masker import MaskSession, mask_text

DEFAULT_MAX_INVESTIGATION_CALLS = 40
DEFAULT_MAX_FILE_BYTES = 65_536
DEFAULT_MAX_SEARCHES_PER_ITERATION = 6
DEFAULT_CHANGE_WINDOW = timedelta(hours=4)
DEFAULT_MIXED_TZ_WINDOW = timedelta(hours=24)
MAX_TRACE_DETAIL_LEN = 300
MAX_HYPOTHESES = 5
MAX_SNIPPETS_PER_HYPOTHESIS = 6
MAX_SNIPPET_CHARS = 1500
MAX_EVAL_REASON_LEN = 200
MAX_WIDENING_LOOPS = 1

_SHA_HEX_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_.:/-]{3,}")
_DIFF_PATH_RE = re.compile(r"^(?:\+\+\+\s+b/|---\s+a/|diff\s+--git\s+a/\S+\s+b/)(.+)$", re.MULTILINE)
_STAT_PATH_RE = re.compile(r"^\s*([A-Za-z0-9_./-]+\.[A-Za-z0-9]+)\s+\|\s+\d+", re.MULTILINE)


class TraceEntry(BaseModel):
    """Single masked, deterministic investigation trace event."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    step: str
    detail: str
    evidence_ids: tuple[str, ...] = ()
    loop: int = 0


class BrokerProposal(BaseModel):
    """Structured broker action proposal subject to read-only and path/SHA validation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    verb: str
    source: str
    path: str = ""
    query: str | list[str] | None = None
    op: str | None = None
    rev: str | None = None
    flags: list[str] | None = None
    limit: int | None = None
    sql: str | None = None
    offset: int = 0
    max_bytes: int | None = None


def _cap_reason_200(value: str) -> str:
    cleaned = " ".join(str(value).split())
    if len(cleaned) <= MAX_EVAL_REASON_LEN:
        return cleaned
    return cleaned[: MAX_EVAL_REASON_LEN - 3] + "..."


Reason200 = Annotated[str, AfterValidator(_cap_reason_200)]


class EvaluateHypothesisOutput(BaseModel):
    """Flat structured model output schema for single-hypothesis evaluation."""

    model_config = ConfigDict(extra="forbid")

    verdict: Literal["supports", "refutes", "inconclusive"]
    evidence_id: str | None = None
    quote: str | None = None
    reason: Reason200 = Field(default="", description="Short reason up to 200 characters")


class HypothesisEvaluation(BaseModel):
    """Validated per-hypothesis evaluation record."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    hypothesis_id: str
    statement: str
    verdict: Literal["supports", "refutes", "inconclusive"]
    evidence_id: str | None = None
    quote: str | None = None
    reason: str = ""
    flagged_neutralized: bool = False
    fabricated_quote_rejected: bool = False
    ordering_risk: str | None = None
    notes: tuple[str, ...] = ()


class HypothesisScore(BaseModel):
    """Transparent deterministic ranking score for a hypothesis."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    hypothesis_id: str
    score: int
    breakdown: tuple[str, ...] = ()
    is_primary: bool = False
    note: str = ""


class InvestigationResult(BaseModel):
    """Bounded investigation summary with separate broker and model usage reporting."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["COMPLETE", "PARTIAL"]
    stop_reason: str
    hypotheses: tuple[Hypothesis, ...] = ()
    evaluations: tuple[HypothesisEvaluation, ...] = ()
    hypothesis_scores: tuple[HypothesisScore, ...] = ()
    hypothesis_notes: tuple[str, ...] = ()
    supported_hypothesis_id: str | None = None
    loops: tuple[LoopRecord, ...] = ()
    missing_evidence: tuple[str, ...] = ()
    ordering_risks: tuple[str, ...] = ()
    change_candidate_window_hours: float = 4.0
    search_terms_used: tuple[str, ...] = ()
    trace: tuple[TraceEntry, ...] = ()
    intake_broker_calls: int = Field(default=0, ge=0)
    investigation_broker_calls: int = Field(default=0, ge=0)
    broker_blocked_calls: int = Field(default=0, ge=0)
    model_calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    wall_clock_seconds: float = Field(default=0.0, ge=0.0)
    dependency_trace: DependencyTrace = Field(default_factory=DependencyTrace)
    timeline: tuple[TimelineEvent, ...] = ()
    audit_log: tuple[AuditEntry, ...] = ()


def _mask_and_cap(text: str, session: MaskSession, max_len: int = MAX_TRACE_DETAIL_LEN) -> str:
    masked, _ = mask_text(text, session)
    if len(masked) <= max_len:
        return masked
    return masked[: max(0, max_len - 3)] + "..."


def _record_trace(
    trace: list[TraceEntry],
    step: str,
    detail: str,
    session: MaskSession,
    *,
    evidence_ids: Sequence[str] = (),
    loop: int = 0,
) -> None:
    trace.append(
        TraceEntry(
            step=step,
            detail=_mask_and_cap(detail, session),
            evidence_ids=tuple(evidence_ids),
            loop=loop,
        )
    )


def validate_relative_path(path: str) -> tuple[bool, str | None]:
    """Validate that ``path`` is relative with no ``..``, no leading ``-``, and no null bytes."""
    if not isinstance(path, str) or not path.strip():
        return False, "path must be a non-empty relative path"
    if "\x00" in path:
        return False, "null byte in path is not allowed"
    if "\n" in path or "\r" in path:
        return False, "newline in path is not allowed"
    if path.startswith("-"):
        return False, f"leading '-' in path is not allowed: {path!r}"
    if path.startswith(("/", "\\")):
        return False, f"absolute path is not allowed: {path!r}"
    if PurePosixPath(path).is_absolute() or PureWindowsPath(path).is_absolute():
        return False, f"absolute path is not allowed: {path!r}"
    norm_parts = path.replace("\\", "/").split("/")
    if any(part == ".." for part in norm_parts):
        return False, f"parent traversal '..' in path is not allowed: {path!r}"
    if ":" in norm_parts[0]:
        return False, f"drive prefix in path is not allowed: {path!r}"
    return True, None


def validate_commit_sha(sha: str, ledger: EvidenceLedger) -> tuple[bool, str | None, str | None]:
    """Validate ``sha`` is 7-40 hex chars AND present in ledger metadata.

    Returns ``(is_valid, resolved_full_sha, error_reason)``.
    """
    if not isinstance(sha, str) or not sha.strip():
        return False, None, "commit SHA must be non-empty"
    if sha.startswith("-") or "\x00" in sha:
        return False, None, f"invalid commit SHA syntax: {sha!r}"
    if not _SHA_HEX_RE.match(sha):
        return False, None, f"commit SHA must be 7 to 40 hex characters: {sha!r}"

    cand_low = sha.lower()
    ledger_shas = sorted(
        {
            str(ev.metadata["sha"]).strip().lower()
            for ev in ledger.all()
            if isinstance(ev.metadata.get("sha"), str)
            and _SHA_HEX_RE.match(str(ev.metadata["sha"]).strip())
        }
    )
    matches = [known for known in ledger_shas if known.startswith(cand_low)]
    if not matches:
        return False, None, f"commit SHA {sha!r} is not present in ledger metadata"
    return True, matches[0], None


def _is_change_like(ev: Evidence) -> bool:
    return is_change_evidence(ev)


def _extract_git_paths(ev: Evidence) -> list[str]:
    paths: list[str] = []
    for m in _DIFF_PATH_RE.finditer(ev.content):
        cand = m.group(1).strip()
        if cand != "/dev/null":
            ok, _ = validate_relative_path(cand)
            if ok:
                paths.append(cand)
    for m in _STAT_PATH_RE.finditer(ev.content):
        cand = m.group(1).strip()
        ok, _ = validate_relative_path(cand)
        if ok:
            paths.append(cand)
    return paths


def extract_grounded_search_terms(
    signals: Sequence[Signal],
    ledger: EvidenceLedger,
    graph: DependencyGraph,
    *,
    intake_report: IntakeReport | None = None,
    max_terms: int = DEFAULT_MAX_SEARCHES_PER_ITERATION,
) -> tuple[str, ...]:
    """Extract search terms strictly from grounded, non-injection-flagged sources.

    Allowed sources only:
    1. Unflagged graph nodes
    2. Valid relative file paths found in unflagged git evidence
    3. Component names in unflagged evidence metadata
    4. Unflagged signal tokens that resolve (``graph.resolve``) to an unflagged graph node
    """
    flagged_ev_ids = {f.evidence_id for f in ledger.injection_flags()}
    flagged_sig_ids = (
        {f.evidence_id for f in intake_report.signal_injection_flags}
        if intake_report is not None
        else set()
    )

    unflagged_evidence = [ev for ev in ledger.all() if ev.id not in flagged_ev_ids]
    if flagged_ev_ids:
        unflagged_graph = build_graph(unflagged_evidence)
        allowed_graph_nodes = set(unflagged_graph.nodes)
    else:
        allowed_graph_nodes = set(graph.nodes)

    ordered: list[str] = []
    seen: set[str] = set()

    def _add(term: str) -> None:
        clean = term.strip()
        if not clean or len(clean) < 2:
            return
        if clean.startswith("-") or "\x00" in clean or "\n" in clean or "\r" in clean:
            return
        low = clean.lower()
        if low in seen:
            return
        seen.add(low)
        ordered.append(clean)

    # 4. Signal tokens resolving via graph.resolve to an unflagged graph node (prioritized first).
    for sig in signals:
        if sig.id in flagged_sig_ids:
            continue
        for tok in _TOKEN_RE.findall(f"{sig.source} {sig.summary}"):
            cands = graph.resolve(tok)
            for cand in cands:
                if cand.node in allowed_graph_nodes and cand.reason in ("exact", "last_segment"):
                    _add(cand.node)

    # 3. Component names in unflagged evidence metadata.
    for ev in unflagged_evidence:
        comp = ev.metadata.get("component")
        if isinstance(comp, str) and comp.strip():
            raw_comp = comp.strip()
            if "/" in raw_comp:
                last_seg = raw_comp.rsplit("/", 1)[-1].strip()
                if last_seg:
                    _add(last_seg)
            else:
                _add(raw_comp)

    # Distinctive component/job identifiers from unflagged error evidence
    # content (runtime-derived, generic). These surface the actual failing
    # component name so deferred search can reach failure lines beyond the
    # intake prefix.
    _IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*(?:_[A-Za-z0-9_]+)+\b")
    _IDENT_STOP = frozenset({
        "java_lang", "runtime_exception", "illegal_state", "null_pointer",
        "connection_reset", "socket_closed", "timed_out",
    })
    for ev in unflagged_evidence:
        if not _is_error_evidence(ev):
            continue
        for m in _IDENT_RE.finditer(ev.content.lower()):
            tok = m.group(0)
            if len(tok) < 4 or tok in _IDENT_STOP:
                continue
            if re.fullmatch(r"\d[\d_\.\-:]*", tok):
                continue
            _add(tok)

    # 2. File paths found in unflagged git evidence.
    for ev in unflagged_evidence:
        if ev.kind == "git_commit":
            for path in sorted(_extract_git_paths(ev)):
                _add(path)

    # 1. Unflagged graph nodes.
    for node in sorted(allowed_graph_nodes):
        _add(node)

    if max_terms <= 0:
        return ()
    return tuple(ordered[:max_terms])


def _build_empty_description(
    verb: str,
    source: str,
    *,
    path: str = "",
    query: str | list[str] | None = None,
    op: str | None = None,
    rev: str | None = None,
) -> tuple[str, str]:
    """Build deterministic ``(reference, description)`` solely from call parameters."""
    if verb == "search":
        q_str = query if isinstance(query, str) else ", ".join(query or [])
        ref = f"{source}:search({path or '.'}) query={q_str}"
        desc = f"Empty broker search result on {source} path={path or '.'!r} query={q_str!r}"
        return ref, desc
    op_tag = f" op={op}" if op else ""
    rev_tag = f" rev={rev}" if rev else ""
    ref = f"{source}:{verb}({path or '.'}){op_tag}{rev_tag}"
    desc = f"Empty broker {verb} result on {source} path={path or '.'!r}{op_tag}{rev_tag}"
    return ref, desc


def execute_broker_proposal(
    broker: ReadOnlyBroker,
    ledger: EvidenceLedger,
    proposal: BrokerProposal,
    trace: list[TraceEntry],
    mask_session: MaskSession,
    *,
    loop: int = 0,
) -> list[Evidence]:
    """Validate and execute one broker proposal, tracing rejections and recording empty results."""
    verb = proposal.verb
    if verb not in ("list", "read", "search", "query"):
        try:
            broker.call(verb, proposal.source)
        except BlockedOperation as exc:
            _record_trace(
                trace,
                "blocked_proposal",
                f"Blocked non-read-only verb {verb!r} on {proposal.source}: {exc}",
                mask_session,
                loop=loop,
            )
            return []

    if proposal.path:
        # For git diff/show/rev-parse, validate SHA vs relative path depending on op.
        if proposal.op == "show":
            if ":" in proposal.path:
                rev_part, rel_part = proposal.path.split(":", 1)
                ok_sha, _, err_sha = validate_commit_sha(rev_part, ledger)
                if not ok_sha:
                    _record_trace(
                        trace,
                        "rejected_sha",
                        f"Rejected git show SHA {rev_part!r}: {err_sha}",
                        mask_session,
                        loop=loop,
                    )
                    return []
                ok_path, err_path = validate_relative_path(rel_part)
                if not ok_path:
                    _record_trace(
                        trace,
                        "rejected_path",
                        f"Rejected git show path {rel_part!r}: {err_path}",
                        mask_session,
                        loop=loop,
                    )
                    return []
            else:
                ok_sha, _, err_sha = validate_commit_sha(proposal.path, ledger)
                if not ok_sha:
                    _record_trace(
                        trace,
                        "rejected_sha",
                        f"Rejected git show SHA {proposal.path!r}: {err_sha}",
                        mask_session,
                        loop=loop,
                    )
                    return []
        elif proposal.op == "diff":
            sep = "..." if "..." in proposal.path else (".." if ".." in proposal.path else None)
            if sep is None:
                ok_sha, _, err_sha = validate_commit_sha(proposal.path, ledger)
                if not ok_sha:
                    _record_trace(
                        trace,
                        "rejected_sha",
                        f"Rejected git diff SHA {proposal.path!r}: {err_sha}",
                        mask_session,
                        loop=loop,
                    )
                    return []
            else:
                left, right = proposal.path.split(sep, 1)
                for part in (left, right):
                    ok_sha, _, err_sha = validate_commit_sha(part, ledger)
                    if not ok_sha:
                        _record_trace(
                            trace,
                            "rejected_sha",
                            f"Rejected git diff SHA {part!r}: {err_sha}",
                            mask_session,
                            loop=loop,
                        )
                        return []
        elif proposal.op == "rev-parse":
            ok_sha, _, err_sha = validate_commit_sha(proposal.path, ledger)
            if not ok_sha:
                _record_trace(
                    trace,
                    "rejected_sha",
                    f"Rejected git rev-parse SHA {proposal.path!r}: {err_sha}",
                    mask_session,
                    loop=loop,
                )
                return []
        else:
            ok_path, err_path = validate_relative_path(proposal.path)
            if not ok_path:
                _record_trace(
                    trace,
                    "rejected_path",
                    f"Rejected path {proposal.path!r}: {err_path}",
                    mask_session,
                    loop=loop,
                )
                return []

    if proposal.rev is not None:
        ok_sha, _, err_sha = validate_commit_sha(proposal.rev, ledger)
        if not ok_sha:
            _record_trace(
                trace,
                "rejected_sha",
                f"Rejected rev SHA {proposal.rev!r}: {err_sha}",
                mask_session,
                loop=loop,
            )
            return []

    kwargs: dict[str, Any] = {}
    if verb == "list":
        if proposal.path:
            kwargs["path"] = proposal.path
        if proposal.op is not None:
            kwargs["op"] = proposal.op
        if proposal.rev is not None:
            kwargs["rev"] = proposal.rev
        if proposal.flags is not None:
            kwargs["flags"] = proposal.flags
        if proposal.limit is not None:
            kwargs["limit"] = proposal.limit
    elif verb == "read":
        kwargs["path"] = proposal.path
        if proposal.offset:
            kwargs["offset"] = proposal.offset
        if proposal.max_bytes is not None:
            kwargs["max_bytes"] = proposal.max_bytes
        if proposal.op is not None:
            kwargs["op"] = proposal.op
        if proposal.rev is not None:
            kwargs["rev"] = proposal.rev
        if proposal.flags is not None:
            kwargs["flags"] = proposal.flags
    elif verb == "search":
        if proposal.query is None:
            _record_trace(
                trace,
                "blocked_proposal",
                "Search proposal missing query parameter",
                mask_session,
                loop=loop,
            )
            return []
        kwargs["query"] = proposal.query
        if proposal.path:
            kwargs["path"] = proposal.path
        if proposal.op is not None:
            kwargs["op"] = proposal.op
        if proposal.rev is not None:
            kwargs["rev"] = proposal.rev
        if proposal.flags is not None:
            kwargs["flags"] = proposal.flags
        if proposal.limit is not None:
            kwargs["limit"] = proposal.limit
    elif verb == "query":
        if proposal.sql is None:
            _record_trace(
                trace,
                "blocked_proposal",
                "SQL query proposal missing sql parameter",
                mask_session,
                loop=loop,
            )
            return []
        kwargs["sql"] = proposal.sql

    try:
        res = broker.call(verb, proposal.source, **kwargs)
    except BlockedOperation as exc:
        _record_trace(
            trace,
            "blocked_proposal",
            f"Broker blocked {verb} on {proposal.source}: {exc}",
            mask_session,
            loop=loop,
        )
        return []
    except (FileNotFoundError, OSError, GitSourceError) as exc:
        _record_trace(
            trace,
            "broker_error",
            f"Broker {verb} failed on {proposal.source}: {exc}",
            mask_session,
            loop=loop,
        )
        return []

    if not res.content.strip():
        if verb in ("search", "read"):
            ref, desc = _build_empty_description(
                verb,
                proposal.source,
                path=proposal.path,
                query=proposal.query,
                op=proposal.op,
                rev=proposal.rev,
            )
            empty_ev = ledger.record_empty_result(proposal.source, ref, desc)
            _record_trace(
                trace,
                "empty_result",
                desc,
                mask_session,
                evidence_ids=[empty_ev.id],
                loop=loop,
            )
            return [empty_ev]
        return []

    stored = ledger.ingest(res)
    if not stored and verb in ("search", "read"):
        ref, desc = _build_empty_description(
            verb,
            proposal.source,
            path=proposal.path,
            query=proposal.query,
            op=proposal.op,
            rev=proposal.rev,
        )
        empty_ev = ledger.record_empty_result(proposal.source, ref, desc)
        _record_trace(
            trace,
            "empty_result",
            desc,
            mask_session,
            evidence_ids=[empty_ev.id],
            loop=loop,
        )
        return [empty_ev]

    _record_trace(
        trace,
        verb,
        f"Executed {verb} on {proposal.source} path={proposal.path or '.'!r} -> {len(stored)} item(s)",
        mask_session,
        evidence_ids=[e.id for e in stored],
        loop=loop,
    )
    return stored


def _build_investigation_broker(
    bundle_root: Path,
    intake_report: IntakeReport,
    mask_session: MaskSession,
    *,
    repo_root: str | Path | None = None,
    max_calls: int = DEFAULT_MAX_INVESTIGATION_CALLS,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    clock: Clock | None = None,
) -> ReadOnlyBroker:
    resolved_bundle = Path(bundle_root).resolve(strict=True)
    if repo_root is not None:
        check_bundle_root(resolved_bundle, repo_root)

    sources: dict[str, Any] = {
        "files": make_bundle_source(
            resolved_bundle,
            name="files",
            max_bytes=max_file_bytes,
            clock=clock,
        )
    }
    for idx, repo_rel in enumerate(intake_report.git_repos):
        repo_path = resolved_bundle if repo_rel == "." else resolved_bundle / repo_rel
        src_name = "git" if idx == 0 else f"git_{idx}"
        sources[src_name] = GitReadOnlySource(
            repo_path,
            root=resolved_bundle,
            name=src_name,
            max_bytes=max_file_bytes,
            clock=clock,
        )
    for idx, db_rel in enumerate(intake_report.sqlite_sources):
        try:
            db_path = (resolved_bundle / db_rel).resolve(strict=True)
        except OSError:
            continue
        if not db_path.is_relative_to(resolved_bundle) or not db_path.is_file():
            continue
        src_name = "sqlite" if idx == 0 else f"sqlite_{idx}"
        sources[src_name] = SqliteReadOnlySource(
            db_path,
            name=src_name,
            max_bytes=max_file_bytes,
            clock=clock,
        )
    return ReadOnlyBroker(
        sources,
        mask_session,
        max_calls=max_calls,
        max_bytes_per_call=max_file_bytes,
        clock=clock,
    )


def _earliest_failure_ts(
    signals: Sequence[Signal],
    ledger: EvidenceLedger,
    graph: DependencyGraph,
    *,
    component: str | None = None,
) -> datetime | None:
    ff_cands = compute_first_failure_candidates(signals, ledger, graph)
    ff_times = [c.earliest_error_ts for c in ff_cands if c.earliest_error_ts is not None]
    if ff_times:
        return min(ff_times)

    flagged_ids = {f.evidence_id for f in ledger.injection_flags()}
    comp_low = component.lower() if component and component.lower() != "unknown" else None
    comp_times: list[datetime] = []
    any_times: list[datetime] = []
    for ev in ledger.all():
        if ev.id in flagged_ids or ev.timestamp is None:
            continue
        if not is_failure_evidence(ev):
            continue
        any_times.append(ev.timestamp)
        if comp_low and (
            comp_low in ev.content.lower()
            or comp_low in str(ev.metadata.get("component", "")).lower()
        ):
            comp_times.append(ev.timestamp)

    if comp_times:
        return min(comp_times)
    if any_times:
        return min(any_times)
    return None


def _compute_change_window_and_candidates(
    signals: Sequence[Signal],
    ledger: EvidenceLedger,
    graph: DependencyGraph,
    timeline: Sequence[TimelineEvent],
    trace: list[TraceEntry],
    mask_session: MaskSession,
    *,
    component: str | None = None,
    default_window: timedelta,
    mixed_tz_window: timedelta,
) -> tuple[list[ChangeCandidate], float, datetime | None]:
    sig_times = [s.timestamp for s in signals if s.timestamp is not None]
    earliest_sig_ts = min(sig_times) if sig_times else None
    ff_ts = _earliest_failure_ts(signals, ledger, graph, component=component)
    focus_ts = earliest_sig_ts or ff_ts

    evidence = ledger.all()
    change_ids = {ev.id for ev in evidence if _is_change_like(ev)}
    caveats = ordering_caveats(evidence, focus_ts=focus_ts, focus_ids=change_ids)

    unhinted_mixed_tz = any(
        "Mixed timezone basis:" in c and "ordering between the groups is uncertain" in c
        for c in caveats
    )

    if unhinted_mixed_tz:
        window_hours = mixed_tz_window.total_seconds() / 3600.0
        _record_trace(
            trace,
            "timezone_widening",
            (
                f"Unhinted mixed-timezone basis reported by ordering_caveats; "
                f"widening change-candidate window to {window_hours:.1f}h around focus timestamp."
            ),
            mask_session,
        )
        if focus_ts is not None:
            cands = change_candidates(
                timeline,
                evidence,
                focus_ts + mixed_tz_window,
                mixed_tz_window * 2,
            )
        else:
            cands = []
        return cands, window_hours, focus_ts

    window_hours = default_window.total_seconds() / 3600.0
    cands = (
        change_candidates(timeline, evidence, focus_ts, default_window)
        if focus_ts is not None
        else []
    )
    return cands, window_hours, focus_ts


def _cap_snippet_text(text: str, max_chars: int = MAX_SNIPPET_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    cutoff = text.rfind("\n", 0, max_chars - 20)
    if cutoff <= 0:
        cutoff = max_chars - 20
    return text[:cutoff].rstrip() + "\n... [snippet truncated]"


def _select_playbooks(
    triage_result: TriageResult,
    playbooks: dict[str, Playbook],
) -> list[Playbook]:
    chosen: list[Playbook] = []
    for pid in triage_result.playbook_ids:
        pb = playbooks.get(pid)
        if pb is not None and pb not in chosen:
            chosen.append(pb)
    if not chosen and "generic_fallback" in playbooks:
        chosen.append(playbooks["generic_fallback"])
    return chosen


def generate_hypotheses(
    triage_result: TriageResult,
    signals: Sequence[Signal],
    ledger: EvidenceLedger,
    graph: DependencyGraph,
    playbooks: dict[str, Playbook],
    *,
    max_hypotheses: int = MAX_HYPOTHESES,
) -> tuple[Hypothesis, ...]:
    """Deterministically instantiate up to 5 hypotheses from selected playbooks (no model call)."""
    selected_pbs = _select_playbooks(triage_result, playbooks)
    ff_cands = compute_first_failure_candidates(signals, ledger, graph)

    components: list[str] = []
    for cand in ff_cands:
        if cand.component not in components:
            components.append(cand.component)
    if (
        triage_result.first_affected_component
        and triage_result.first_affected_component.lower() != "unknown"
        and triage_result.first_affected_component not in components
    ):
        components.insert(0, triage_result.first_affected_component)
    if triage_result.first_affected_component:
        for up in graph.upstream(triage_result.first_affected_component, depth=2):
            if up not in components:
                components.append(up)
    if not components:
        components.append("the affected component")

    statements: list[tuple[str, str]] = []
    seen: set[str] = set()

    def _add_stmt(raw: str, cause_kind: str) -> None:
        clean = " ".join(raw.split()).strip()
        if not clean:
            return
        low = clean.lower()
        if low in seen:
            return
        seen.add(low)
        statements.append((clean, cause_kind))

    if not triage_result.is_real_incident:
        _add_stmt(
            f"The alert on {components[0]} reflects planned maintenance or transient noise that recovered.",
            "generic",
        )

    def _pb_kind(pb: Playbook, idx: int) -> str:
        if idx < len(pb.hypothesis_kinds):
            return pb.hypothesis_kinds[idx]
        return "failure"

    for pb in selected_pbs:
        for idx, tmpl in enumerate(pb.hypothesis_templates):
            target_comp = components[0]
            try:
                stmt = tmpl.format(component=target_comp)
            except (KeyError, ValueError, IndexError):
                stmt = tmpl.replace("{component}", target_comp)
            _add_stmt(stmt, _pb_kind(pb, idx))
            if len(statements) >= max_hypotheses:
                break
        if len(statements) >= max_hypotheses:
            break

    # If still under cap and we have upstream/additional candidate components, instantiate extra templates.
    if len(statements) < max_hypotheses and len(components) > 1:
        for comp in components[1:]:
            for pb in selected_pbs:
                for idx, tmpl in enumerate(pb.hypothesis_templates):
                    try:
                        stmt = tmpl.format(component=comp)
                    except (KeyError, ValueError, IndexError):
                        stmt = tmpl.replace("{component}", comp)
                    _add_stmt(stmt, _pb_kind(pb, idx))
                    if len(statements) >= max_hypotheses:
                        break
                if len(statements) >= max_hypotheses:
                    break
            if len(statements) >= max_hypotheses:
                break

    return tuple(
        Hypothesis(id=f"H-{idx:03d}", statement=stmt, status="open", cause_kind=kind)
        for idx, (stmt, kind) in enumerate(statements[:max_hypotheses], start=1)
    )


@lru_cache(maxsize=1)
def _template_kind_patterns() -> tuple[tuple[re.Pattern[str], str], ...]:
    """Compile playbook hypothesis templates to categorize unannotated hypotheses."""
    try:
        pbs, _ = load_playbooks(Path(__file__).resolve().parent.parent / "playbooks")
    except Exception:
        return ()
    out: list[tuple[re.Pattern[str], str]] = []
    for pb in pbs.values():
        for idx, tmpl in enumerate(pb.hypothesis_templates):
            kind = pb.hypothesis_kinds[idx] if idx < len(pb.hypothesis_kinds) else "failure"
            escaped = re.escape(tmpl).replace(r"\{component\}", r".+?")
            out.append((re.compile(rf"^{escaped}$", re.IGNORECASE), kind))
    return tuple(out)


def _resolved_cause_kind(hypothesis: Hypothesis) -> str | None:
    if hypothesis.cause_kind is not None:
        return hypothesis.cause_kind
    text = " ".join(hypothesis.statement.split())
    for pattern, kind in _template_kind_patterns():
        if pattern.match(text):
            return kind
    return None


def _is_change_hypothesis(hypothesis: Hypothesis) -> bool:
    """True for hypotheses anchored on a code/config/policy/credential change."""
    return _resolved_cause_kind(hypothesis) == "change"


def _slice_commit_hunks_for_component(
    ev: Evidence,
    component: str,
    max_chars: int = MAX_SNIPPET_CHARS,
) -> Evidence:
    """When a commit diff exceeds ``max_chars``, keep header + hunks touching ``component``."""
    if len(ev.content) <= max_chars:
        return ev
    if ev.kind != "git_commit" and "diff --git " not in ev.content:
        return ev

    comp_low = component.strip().lower()
    tokens = identifier_variants(comp_low)

    lines = ev.content.splitlines()
    header: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    cur_path: str | None = None
    cur_lines: list[str] = []
    for line in lines:
        if line.startswith("diff --git "):
            if cur_path is not None:
                sections.append((cur_path, cur_lines))
            parts = line.split()
            cur_path = parts[-1][2:] if len(parts) >= 4 and parts[-1].startswith("b/") else line
            cur_lines = [line]
        elif cur_path is None:
            header.append(line)
        else:
            cur_lines.append(line)
    if cur_path is not None:
        sections.append((cur_path, cur_lines))

    matched = [
        sec_lines
        for sec_path, sec_lines in sections
        if any(tok in sec_path.lower() for tok in tokens if len(tok) >= 3)
    ]
    if not matched:
        return ev
    sliced = "\n".join(header + [ln for sec in matched for ln in sec])
    if len(sliced) >= len(ev.content):
        return ev
    return ev.model_copy(update={"content": sliced})


def rank_snippets_for_hypothesis(
    hypothesis: Hypothesis,
    signals: Sequence[Signal],
    ledger: EvidenceLedger,
    *,
    limit: int = MAX_SNIPPETS_PER_HYPOTHESIS,
    graph: DependencyGraph | None = None,
    change_candidate_ids: set[str] | None = None,
) -> tuple[Evidence, ...]:
    """Rank ledger evidence for a single hypothesis, reserving slots for its source evidence.

    Reserved slots (capped by ``limit``) are populated BEFORE general ranking:
    - change-candidate hypothesis: candidate commit/change evidence (large diffs
      sliced to hunks touching the hypothesis component's files);
    - upstream-anomaly hypothesis: error evidence attributable to that component.
    Generic template hypotheses without a specific source get no reserved slot.
    """
    all_ev = ledger.all()
    hyp_tokens = {
        tok.lower()
        for tok in _TOKEN_RE.findall(hypothesis.statement)
        if len(tok) >= 3
        and tok.lower() not in {"the", "and", "for", "with", "from", "that", "this", "was"}
    }
    sig_tokens = {
        tok.lower()
        for sig in signals
        for tok in _TOKEN_RE.findall(f"{sig.source} {sig.summary}")
        if len(tok) >= 3
    }
    sig_times = [s.timestamp for s in signals if s.timestamp is not None]
    earliest_sig_ts = min(sig_times) if sig_times else None

    known_comps = sorted(
        {
            *(graph.nodes if graph is not None else ()),
            *(
                str(ev.metadata[k]).strip()
                for ev in all_ev
                for k in ("component", "job", "table", "service", "task")
                if isinstance(ev.metadata.get(k), str) and str(ev.metadata[k]).strip()
            ),
        }
    )
    comp = _hypothesis_component(hypothesis.statement, known_comps)
    is_generic = _is_generic_template_statement(hypothesis)
    is_change_hyp = _is_change_hypothesis(hypothesis)
    chg_ids = change_candidate_ids or set()

    reserved: list[Evidence] = []
    # Explicit supporting evidence already attached to the hypothesis (not generic template).
    if hypothesis.supporting_evidence_ids and not is_generic:
        sup_set = set(hypothesis.supporting_evidence_ids)
        for ev in all_ev:
            if ev.id in sup_set and ev.kind != "empty_result":
                reserved.append(
                    _slice_commit_hunks_for_component(ev, comp) if comp else ev
                )

    if not is_generic:
        if is_change_hyp:
            # Prefer candidate commits/changes attributable to the hypothesis component.
            chg_pool = [
                ev
                for ev in all_ev
                if ev.kind != "empty_result"
                and (ev.id in chg_ids or (ev.kind == "git_commit" and _is_change_like(ev)))
            ]
            chg_pool.sort(
                key=lambda ev: (
                    0 if (comp and _evidence_directly_attributes_component(ev, comp)) else 1,
                    0 if ev.id in chg_ids else 1,
                    0 if ev.kind == "git_commit" else 1,
                    -(ev.timestamp.timestamp() if ev.timestamp else 0.0),
                    ev.id,
                )
            )
            for ev in chg_pool:
                if comp and _evidence_directly_attributes_component(ev, comp):
                    reserved.append(_slice_commit_hunks_for_component(ev, comp))
                elif ev.id in chg_ids and not reserved:
                    reserved.append(
                        _slice_commit_hunks_for_component(ev, comp) if comp else ev
                    )
        elif comp is not None:
            # Upstream-anomaly hypothesis: reserve error evidence of that component.
            err_pool = [
                ev
                for ev in all_ev
                if ev.kind != "empty_result"
                and _is_error_evidence(ev)
                and _evidence_directly_attributes_component(ev, comp)
            ]
            err_pool.sort(
                key=lambda ev: (
                    ev.timestamp.timestamp() if ev.timestamp else float("inf"),
                    ev.id,
                )
            )
            reserved.extend(err_pool[:2])

    def _score(ev: Evidence) -> tuple[int, int, int, int, float, str]:
        is_empty = 1 if ev.kind == "empty_result" else 0
        blob = " ".join(
            [
                ev.content.lower(),
                str(ev.metadata.get("component", "")).lower(),
                str(ev.metadata.get("reference", "")).lower(),
            ]
        )
        hyp_hits = sum(1 for tok in hyp_tokens if tok in blob)
        sig_hits = sum(1 for tok in sig_tokens if tok in blob)
        is_chg = 0 if _is_change_like(ev) else 1
        has_err = 0 if is_anomaly_evidence(ev) else 1
        dist = (
            abs((earliest_sig_ts - ev.timestamp).total_seconds())
            if earliest_sig_ts is not None and ev.timestamp is not None
            else float(10**9)
        )
        return (is_empty, -(hyp_hits * 2 + sig_hits), is_chg, has_err, dist, ev.id)

    selected: list[Evidence] = []
    seen_bodies: set[tuple[str, str]] = set()
    for ev in reserved:
        body_key = (ev.kind, " ".join(ev.content.split()))
        if body_key in seen_bodies:
            continue
        seen_bodies.add(body_key)
        selected.append(ev)
        if len(selected) >= limit:
            return tuple(selected)

    ranked = sorted(all_ev, key=_score)
    for ev in ranked:
        body_key = (ev.kind, " ".join(ev.content.split()))
        if body_key in seen_bodies:
            continue
        seen_bodies.add(body_key)
        selected.append(ev)
        if len(selected) >= limit:
            break
    return tuple(selected)


def evaluate_hypotheses(
    hypotheses: Sequence[Hypothesis],
    signals: Sequence[Signal],
    ledger: EvidenceLedger,
    graph: DependencyGraph,
    client: GovernedClient,
    mask_session: MaskSession,
    *,
    first_failure_ts: datetime | None = None,
    has_mixed_tz_caveat: bool = False,
    change_candidate_ids: set[str] | None = None,
    trace: list[TraceEntry] | None = None,
    loop: int = 0,
    max_hypotheses: int = MAX_HYPOTHESES,
) -> tuple[list[HypothesisEvaluation], bool, str | None]:
    """Evaluate up to 5 hypotheses (1 model call each) with strict quote & flag checks."""
    system_prompt, _ = load_prompt_template("evaluate_hypothesis.txt")
    flagged_ids = {f.evidence_id for f in ledger.injection_flags()}
    evaluations: list[HypothesisEvaluation] = []

    for hyp in list(hypotheses)[:max_hypotheses]:
        snippets = rank_snippets_for_hypothesis(
            hyp,
            signals,
            ledger,
            graph=graph,
            change_candidate_ids=change_candidate_ids,
        )
        snippet_blocks: list[str] = []
        for ev in snippets:
            ref = str(ev.metadata.get("reference", ""))
            ts_str = ev.timestamp.isoformat() if ev.timestamp else "untimed"
            flag_tag = " [FLAGGED]" if ev.id in flagged_ids else ""
            header = f"{ev.id} | kind={ev.kind} | ref={ref} | ts={ts_str}{flag_tag}"
            body = _cap_snippet_text(ev.content)
            snippet_blocks.append(f"{header}\n{wrap_untrusted(ev.id, ev.source, body)}")

        snippets_text = "\n\n".join(snippet_blocks) if snippet_blocks else "(no evidence)"
        user_content = (
            f"{UNTRUSTED_DATA_NOTICE}\n\n"
            f"## HYPOTHESIS {hyp.id}\n{hyp.statement}\n\n"
            f"## EVIDENCE SNIPPETS (up to {MAX_SNIPPETS_PER_HYPOTHESIS})\n{snippets_text}"
        )
        req = ModelRequest(
            system=system_prompt,
            messages=[ModelMessage(role="user", content=user_content)],
            max_output_tokens=512,
            response_schema=EvaluateHypothesisOutput,
            purpose="evaluate_hypothesis",
        )

        try:
            resp = client.complete(req)
        except LLMBudgetExceeded as exc:
            if trace is not None:
                _record_trace(
                    trace,
                    "budget_exhausted",
                    f"LLM budget exhausted while evaluating {hyp.id}: {exc}",
                    mask_session,
                    loop=loop,
                )
            return evaluations, True, f"LLM budget exhausted: {exc}"
        except (ContextTooLarge, EgressBlocked, InvalidModelOutput, ProviderError) as exc:
            err_note = _cap_reason_200(f"model evaluation failed: {type(exc).__name__}")
            evaluations.append(
                HypothesisEvaluation(
                    hypothesis_id=hyp.id,
                    statement=hyp.statement,
                    verdict="inconclusive",
                    reason=err_note,
                    notes=(err_note,),
                )
            )
            if trace is not None:
                _record_trace(
                    trace,
                    "evaluate_hypothesis",
                    f"{hyp.id}: inconclusive ({err_note})",
                    mask_session,
                    loop=loop,
                )
            continue

        parsed = resp.parsed
        if not isinstance(parsed, EvaluateHypothesisOutput):
            evaluations.append(
                HypothesisEvaluation(
                    hypothesis_id=hyp.id,
                    statement=hyp.statement,
                    verdict="inconclusive",
                    reason="missing structured evaluation output",
                    notes=("missing structured evaluation output",),
                )
            )
            continue

        verdict: Literal["supports", "refutes", "inconclusive"] = parsed.verdict
        ev_id = parsed.evidence_id.strip() if isinstance(parsed.evidence_id, str) and parsed.evidence_id.strip() else None
        quote = parsed.quote.strip() if isinstance(parsed.quote, str) and parsed.quote.strip() else None
        reason_masked, _ = mask_text(parsed.reason, mask_session)
        reason = _cap_reason_200(reason_masked)
        notes: list[str] = []
        fabricated_rejected = False
        flagged_neutralized = False
        ordering_risk: str | None = None

        cited_ev = ledger.get(ev_id) if ev_id is not None else None
        if verdict in ("supports", "refutes"):
            if cited_ev is None or quote is None or not ledger.contains_quote(cited_ev.id, quote):
                verdict = "inconclusive"
                fabricated_rejected = True
                if cited_ev is None:
                    ev_id = None
                quote = None
                notes.append("fabricated or missing quote/evidence_id; downgraded to inconclusive")
            elif verdict == "supports" and cited_ev.id in flagged_ids:
                verdict = "inconclusive"
                flagged_neutralized = True
                notes.append(
                    f"flagged evidence {cited_ev.id} cannot support a hypothesis; downgraded to inconclusive"
                )
            elif verdict == "supports":
                if (
                    has_mixed_tz_caveat
                    and first_failure_ts is not None
                    and cited_ev.timestamp is not None
                    and cited_ev.timestamp > first_failure_ts
                ):
                    ordering_risk = (
                        f"Ordering risk: cited cause {cited_ev.id} ({cited_ev.timestamp.isoformat()}) "
                        f"is later than first failure ({first_failure_ts.isoformat()}) under mixed-timezone caveat"
                    )
                    notes.append(ordering_risk)
        else:
            # For inconclusive verdict, keep evidence_id only if it exists and quote only if verified.
            if cited_ev is None:
                ev_id = None
                quote = None
            elif quote is not None and not ledger.contains_quote(cited_ev.id, quote):
                quote = None

        ev_eval = HypothesisEvaluation(
            hypothesis_id=hyp.id,
            statement=hyp.statement,
            verdict=verdict,
            evidence_id=ev_id,
            quote=quote,
            reason=reason,
            flagged_neutralized=flagged_neutralized,
            fabricated_quote_rejected=fabricated_rejected,
            ordering_risk=ordering_risk,
            notes=tuple(notes),
        )
        evaluations.append(ev_eval)
        if trace is not None:
            _record_trace(
                trace,
                "evaluate_hypothesis",
                f"{hyp.id} -> {verdict}" + (f" ({ev_id})" if ev_id else "") + (f": {'; '.join(notes)}" if notes else ""),
                mask_session,
                evidence_ids=[ev_id] if ev_id else (),
                loop=loop,
            )

    return evaluations, False, None


def _evidence_matches_checklist_source(
    ev: Evidence,
    source_name: str,
    graph: DependencyGraph,
) -> bool:
    if ev.kind == "empty_result":
        return False
    ref_low = str(ev.metadata.get("reference", "")).lower()
    src_low = ev.source.lower()
    if src_low == source_name:
        return True
    if f"/{source_name}/" in f"/{ref_low}" or ref_low.startswith(f"{source_name}/"):
        return True
    if source_name == "logs":
        if ev.kind in ("log_chunk", "log"):
            return True
        if ev.kind == "log_search_excerpt" and ".log" in ref_low:
            return True
        return False
    if source_name == "git":
        return ev.kind == "git_commit" or src_low.startswith("git")
    if source_name == "config":
        return ev.kind == "config" or "config" in ref_low
    if source_name == "data":
        return ev.kind == "csv_chunk" or ref_low.split("[")[0].strip().endswith(".csv")
    if source_name == "lineage":
        return len(graph.edges) > 0 or "lineage" in ref_low
    if source_name == "run_history":
        return "run_history" in ref_low or (
            ev.kind in ("json_record", "jsonl_record")
            and bool(
                json_field_values(
                    ev, frozenset({"run_id", "job_name", "outcome", "started_at", "finished_at"})
                )
            )
        )
    if source_name == "audit":
        return "audit" in ref_low or "iam" in ref_low or is_audit_evidence(ev)
    if source_name == "past_incidents":
        return "past_incidents" in ref_low
    return False


def _hypothesis_component(statement: str, known_components: Sequence[str]) -> str | None:
    """Return the longest known component identifier mentioned in ``statement``."""
    low = statement.lower()
    matches = [c for c in known_components if c and c.lower() in low]
    if not matches:
        return None
    matches.sort(key=lambda c: (-len(c), c))
    return matches[0]


def _hypothesis_cause_kind(statement: str, component: str | None) -> str:
    """Normalize a hypothesis statement into a generic cause-kind key."""
    norm = statement.lower()
    if component:
        norm = norm.replace(component.lower(), "{component}")
    return " ".join(re.findall(r"[a-z0-9_{}]+", norm))


def _evidence_directly_attributes_component(
    ev: Evidence,
    component: str,
    quote: str | None = None,
) -> bool:
    """True when ``ev`` (metadata, reference/path, or verified quote) names ``component``."""
    comp_low = component.strip().lower()
    if not comp_low or comp_low in ("unknown", "the affected component"):
        return False
    # Strip common file/role suffixes so path stems match normalized node names.
    tokens = identifier_variants(comp_low)
    for key in ("component", "job", "table", "service", "task", "resource"):
        val = ev.metadata.get(key)
        if isinstance(val, str) and val.strip():
            v_low = val.strip().lower()
            if any(tok in v_low or v_low in tok for tok in tokens if len(tok) >= 3):
                return True
    ref_low = str(ev.metadata.get("reference", "")).lower()
    if any(tok in ref_low for tok in tokens if len(tok) >= 3):
        return True
    if ev.kind.startswith("log") or ev.kind in ("jsonl_record", "json_record"):
        # Log/JSON lines name their emitting component in the body itself.
        body_low = ev.content.lower()
        if any(tok in body_low for tok in tokens if len(tok) >= 3):
            return True
    if ev.kind == "git_commit" or "diff --git " in ev.content:
        # Match changed file paths only (---/+++/diff --git), not arbitrary SQL body words.
        for gp in _extract_git_paths(ev):
            gp_low = gp.lower()
            if any(tok in gp_low for tok in tokens if len(tok) >= 3):
                return True
    if quote:
        q_low = quote.lower()
        if any(tok in q_low for tok in tokens if len(tok) >= 3):
            return True
    return False


def _is_generic_template_statement(hypothesis: Hypothesis) -> bool:
    """True for broad template hypotheses with no specific cause anchor."""
    return _resolved_cause_kind(hypothesis) == "generic"


def _is_error_evidence(ev: Evidence) -> bool:
    return is_failure_evidence(ev)


def _deduplicate_hypotheses(
    hypotheses: Sequence[Hypothesis],
    known_components: Sequence[str],
) -> list[Hypothesis]:
    """De-duplicate hypotheses by ``(cause_kind, component)`` and merge evidence IDs."""
    merged: dict[tuple[str, str], Hypothesis] = {}
    order: list[tuple[str, str]] = []
    for hyp in hypotheses:
        comp = _hypothesis_component(hyp.statement, known_components) or ""
        key = (_hypothesis_cause_kind(hyp.statement, comp or None), comp.lower())
        if key not in merged:
            merged[key] = hyp
            order.append(key)
        else:
            prev = merged[key]
            sup = list(dict.fromkeys([*prev.supporting_evidence_ids, *hyp.supporting_evidence_ids]))
            ref = list(dict.fromkeys([*prev.refuting_evidence_ids, *hyp.refuting_evidence_ids]))
            status = prev.status
            if sup and status != "supported":
                status = "supported"
            elif ref and status == "open":
                status = "rejected"
            merged[key] = Hypothesis(
                id=prev.id,
                statement=prev.statement,
                status=status,
                supporting_evidence_ids=sup,
                refuting_evidence_ids=ref,
                cause_kind=prev.cause_kind,
            )
    return [merged[k] for k in order]


def discriminate_hypotheses(
    hypotheses: Sequence[Hypothesis],
    evaluations: Sequence[HypothesisEvaluation],
    ledger: EvidenceLedger,
    graph: DependencyGraph,
    *,
    first_affected_component: str | None = None,
    change_candidate_ids: set[str] | None = None,
    first_failure_ts: datetime | None = None,
) -> tuple[
    tuple[Hypothesis, ...],
    tuple[HypothesisEvaluation, ...],
    tuple[HypothesisScore, ...],
    str | None,
    tuple[str, ...],
]:
    """Deduplicate, attribute-check, rank, pick primary, and refute cleanly by evidence."""
    by_id = {ev.id: ev for ev in ledger.all()}
    change_ids = change_candidate_ids or set()
    known_comps = sorted(
        {
            *graph.nodes,
            *([first_affected_component] if first_affected_component and first_affected_component.lower() != "unknown" else []),
        }
    )

    upstream_of_first: set[str] = set()
    if first_affected_component and first_affected_component.lower() != "unknown":
        upstream_of_first.add(first_affected_component.lower())
        for up in graph.upstream(first_affected_component, depth=3):
            upstream_of_first.add(up.lower())

    deduped = _deduplicate_hypotheses(hypotheses, known_comps)
    eval_by_id = {e.hypothesis_id: e for e in evaluations}
    updated_evals: dict[str, HypothesisEvaluation] = dict(eval_by_id)
    notes: list[str] = []

    # 2b: Attribute check on "supports" verdicts.
    for hyp in deduped:
        ev_rec = updated_evals.get(hyp.id)
        if ev_rec is None or ev_rec.verdict != "supports" or not ev_rec.evidence_id:
            continue
        cited_ev = by_id.get(ev_rec.evidence_id)
        if cited_ev is None:
            continue
        comp = _hypothesis_component(hyp.statement, known_comps)
        is_generic = _is_generic_template_statement(hyp)

        direct_attr = bool(
            comp and _evidence_directly_attributes_component(cited_ev, comp, ev_rec.quote)
        )
        neighbour_attr = False
        shared_upstream_attr = False
        if comp and not direct_attr:
            neighbours = set(graph.upstream(comp, depth=1)) | set(graph.downstream(comp, depth=1))
            neighbour_attr = any(
                _evidence_directly_attributes_component(cited_ev, nb, ev_rec.quote)
                for nb in neighbours
            )
            # A change on a shared upstream node (config/pool/lineage ancestor)
            # legitimately explains this downstream component's failure.
            shared_upstream_attr = any(
                _evidence_directly_attributes_component(cited_ev, up, ev_rec.quote)
                for up in graph.upstream(comp, depth=3)
            )
        is_change_match = (cited_ev.id in change_ids) and (
            direct_attr or not comp or cited_ev.kind != "git_commit"
        )

        # In auth/audit events where the component is a cloud resource URI rather than the
        # job node, allow the model's supports verdict when the evidence is a change-like
        # audit/config record and no graph neighbour contradicts it.
        is_audit_change = (
            cited_ev.kind in ("json_record", "jsonl_record")
            and _is_change_like(cited_ev)
        )
        if is_generic and cited_ev.kind in ("log_chunk", "log_search_excerpt") and not direct_attr:
            updated_evals[hyp.id] = ev_rec.model_copy(
                update={
                    "verdict": "inconclusive",
                    "notes": (
                        *ev_rec.notes,
                        "generic template hypothesis cannot be supported by an unattributed log chunk",
                    ),
                }
            )
            notes.append(f"{hyp.id}: downgraded (generic template + unattributed log chunk)")
        elif is_generic and not direct_attr:
            updated_evals[hyp.id] = ev_rec.model_copy(
                update={
                    "verdict": "inconclusive",
                    "notes": (
                        *ev_rec.notes,
                        "generic template hypothesis lacks component-specific evidence",
                    ),
                }
            )
            notes.append(f"{hyp.id}: downgraded (generic template lacks component attribution)")
        elif comp and not (direct_attr or shared_upstream_attr or is_change_match or is_audit_change):
            # If only neighbour matches (and not change match for this component), downgrade.
            if neighbour_attr and cited_ev.id in change_ids:
                updated_evals[hyp.id] = ev_rec.model_copy(
                    update={
                        "verdict": "inconclusive",
                        "notes": (
                            *ev_rec.notes,
                            f"change evidence {cited_ev.id} targets a neighbour, not {comp}",
                        ),
                    }
                )
                notes.append(f"{hyp.id}: downgraded ({cited_ev.id} targets neighbour, not {comp})")
            elif not neighbour_attr:
                updated_evals[hyp.id] = ev_rec.model_copy(
                    update={
                        "verdict": "inconclusive",
                        "notes": (
                            *ev_rec.notes,
                            f"cited evidence {cited_ev.id} not attributable to {comp}",
                        ),
                    }
                )
                notes.append(f"{hyp.id}: downgraded ({cited_ev.id} not attributable to {comp})")

    # 2c: Score supported hypotheses transparently.
    scores_by_id: dict[str, HypothesisScore] = {}
    supported_ids: list[str] = []
    for hyp in deduped:
        ev_rec = updated_evals.get(hyp.id)
        if ev_rec is None or ev_rec.verdict != "supports" or not ev_rec.evidence_id:
            continue
        cited_ev = by_id.get(ev_rec.evidence_id)
        if cited_ev is None:
            continue
        comp = _hypothesis_component(hyp.statement, known_comps)
        score = 0
        breakdown: list[str] = []
        if cited_ev.id in change_ids:
            score += 3
            breakdown.append(f"+3 change candidate {cited_ev.id} in window")
        if _is_error_evidence(cited_ev):
            err_attr = bool(
                any(
                    _evidence_directly_attributes_component(cited_ev, c, ev_rec.quote)
                    for c in upstream_of_first
                )
                or (comp and _evidence_directly_attributes_component(cited_ev, comp, ev_rec.quote))
            )
            if err_attr:
                score += 2
                breakdown.append(f"+2 error evidence {cited_ev.id} on affected/upstream component")
        # Independent kinds beyond 1 (if multiple evidence IDs merged).
        ev_ids_for_hyp = list(dict.fromkeys([ev_rec.evidence_id, *hyp.supporting_evidence_ids]))
        kinds = {by_id[eid].kind for eid in ev_ids_for_hyp if eid in by_id}
        if len(kinds) > 1:
            extra = len(kinds) - 1
            score += extra
            breakdown.append(f"+{extra} additional independent evidence kind(s)")
        is_generic = _is_generic_template_statement(hyp)
        has_comp_ev = bool(comp and _evidence_directly_attributes_component(cited_ev, comp, ev_rec.quote))
        if _is_change_hypothesis(hyp) and (has_comp_ev or cited_ev.id in change_ids):
            score += 1
            breakdown.append("+1 specific change hypothesis with attributed change evidence")
        if is_generic and not has_comp_ev:
            score -= 2
            breakdown.append("-2 generic template without component-specific evidence")

        scores_by_id[hyp.id] = HypothesisScore(
            hypothesis_id=hyp.id,
            score=score,
            breakdown=tuple(breakdown),
        )
        supported_ids.append(hyp.id)

    supported_ids.sort(key=lambda hid: (-scores_by_id[hid].score, hid))
    primary_id = supported_ids[0] if supported_ids else None
    primary_ev_ids: set[str] = set()
    primary_score = 0
    if primary_id is not None:
        p_ev = updated_evals[primary_id]
        if p_ev.evidence_id:
            primary_ev_ids.add(p_ev.evidence_id)
        primary_score = scores_by_id[primary_id].score
        scores_by_id[primary_id] = scores_by_id[primary_id].model_copy(
            update={"is_primary": True, "note": "primary hypothesis"}
        )

    final_hyps: list[Hypothesis] = []
    for hyp in deduped:
        ev_rec = updated_evals.get(hyp.id)
        if hyp.id == primary_id and ev_rec is not None and ev_rec.evidence_id:
            final_hyps.append(
                Hypothesis(
                    id=hyp.id,
                    statement=hyp.statement,
                    status="supported",
                    supporting_evidence_ids=[ev_rec.evidence_id],
                    cause_kind=hyp.cause_kind,
                )
            )
            continue

        if hyp.id in supported_ids and primary_id is not None and ev_rec is not None and ev_rec.evidence_id:
            s_obj = scores_by_id[hyp.id]
            disjoint = ev_rec.evidence_id not in primary_ev_ids
            close = (primary_score - s_obj.score) <= 1
            if disjoint and close:
                final_hyps.append(
                    Hypothesis(
                        id=hyp.id,
                        statement=hyp.statement,
                        status="supported",
                        supporting_evidence_ids=[ev_rec.evidence_id],
                        cause_kind=hyp.cause_kind,
                    )
                )
                scores_by_id[hyp.id] = s_obj.model_copy(
                    update={"note": f"competing conflict with {primary_id} (disjoint evidence, score {s_obj.score} vs {primary_score})"}
                )
            else:
                outrank_note = f"outranked by {primary_id} (score {s_obj.score} vs {primary_score})"
                scores_by_id[hyp.id] = s_obj.model_copy(update={"note": outrank_note})
                notes.append(f"{hyp.id}: {outrank_note}")
                final_hyps.append(Hypothesis(id=hyp.id, statement=hyp.statement, status="open", cause_kind=hyp.cause_kind))
            continue

        if ev_rec is not None and ev_rec.verdict == "refutes" and ev_rec.evidence_id:
            final_hyps.append(
                Hypothesis(
                    id=hyp.id,
                    statement=hyp.statement,
                    status="rejected",
                    refuting_evidence_ids=[ev_rec.evidence_id],
                    cause_kind=hyp.cause_kind,
                )
            )
            continue

        # 2e: Refutation by evidence (successful run before failure, no anomaly evidence).
        comp = _hypothesis_component(hyp.statement, known_comps)
        refuted_ev_id: str | None = None
        if primary_id is not None and comp:
            has_anomaly = any(
                _is_error_evidence(ev) and _evidence_directly_attributes_component(ev, comp)
                for ev in ledger.all()
            )
            has_attributed_change = _is_change_hypothesis(hyp) and any(
                ev.id in change_ids
                and (
                    _evidence_directly_attributes_component(ev, comp)
                    or any(
                        _evidence_directly_attributes_component(ev, up)
                        for up in graph.upstream(comp, depth=3)
                    )
                )
                for ev in ledger.all()
            )
            if not has_anomaly and not has_attributed_change:
                for ev in ledger.all():
                    if ev.kind not in ("json_record", "jsonl_record"):
                        continue
                    if not is_success_evidence(ev):
                        continue
                    comps = [c.lower() for c in component_names(ev)]
                    if any(comp.lower() in c or c in comp.lower() for c in comps):
                        if first_failure_ts is None or ev.timestamp is None or ev.timestamp < first_failure_ts:
                            refuted_ev_id = ev.id
                            break
        if refuted_ev_id is not None:
            notes.append(f"{hyp.id}: refuted by successful run {refuted_ev_id} with no anomaly evidence")
            final_hyps.append(
                Hypothesis(
                    id=hyp.id,
                    statement=hyp.statement,
                    status="rejected",
                    refuting_evidence_ids=[refuted_ev_id],
                    cause_kind=hyp.cause_kind,
                )
            )
        else:
            final_hyps.append(Hypothesis(id=hyp.id, statement=hyp.statement, status="open", cause_kind=hyp.cause_kind))

    ordered_scores = tuple(
        scores_by_id[hid] for hid in supported_ids if hid in scores_by_id
    )
    ordered_evals = tuple(updated_evals[h.id] for h in deduped if h.id in updated_evals)
    return tuple(final_hyps), ordered_evals, ordered_scores, primary_id, tuple(notes)


def compute_missing_evidence(
    triage_result: TriageResult,
    playbooks: dict[str, Playbook],
    ledger: EvidenceLedger,
    graph: DependencyGraph,
    *,
    intake_report: IntakeReport | None = None,
) -> tuple[str, ...]:
    """Compute missing evidence descriptions from empty checklist sources, errors, deferrals, and graph warnings."""
    selected_pbs = _select_playbooks(triage_result, playbooks)
    flagged_ids = {f.evidence_id for f in ledger.injection_flags()}
    unflagged_non_empty = [
        ev for ev in ledger.all() if ev.id not in flagged_ids and ev.kind != "empty_result"
    ]

    missing: list[str] = []
    seen: set[str] = set()

    def _add(msg: str) -> None:
        clean = msg.strip()
        if clean and clean not in seen:
            seen.add(clean)
            missing.append(clean)

    for pb in selected_pbs:
        for item in pb.evidence_checklist:
            has_match = any(
                _evidence_matches_checklist_source(ev, item.source, graph)
                for ev in unflagged_non_empty
            )
            if not has_match:
                _add(f"No {item.source} evidence found: {item.purpose}")

    if intake_report is not None:
        for err in intake_report.errors:
            _add(f"Unreachable source: {err}")
        for def_entry in intake_report.deferred:
            _add(f"Truncated or deferred file ({def_entry.reason}): {def_entry.path}")

    unparseable_ids: list[str] = []
    other_warns: list[str] = []
    for warn in graph.warnings:
        if "unparseable SQL skipped" in warn:
            unparseable_ids.append(warn.split(":", 1)[0].strip())
        else:
            other_warns.append(warn)
    if unparseable_ids:
        examples = ", ".join(unparseable_ids[:3])
        if len(unparseable_ids) == 1:
            _add(f"Graph warning: {examples}: unparseable SQL skipped")
        else:
            _add(f"Graph warning: {len(unparseable_ids)} unparseable SQL snippet(s) skipped (e.g. {examples})")
    for warn in other_warns:
        _add(f"Graph warning: {warn}")

    return tuple(missing)


def _widen_retrieval(
    inv_broker: ReadOnlyBroker,
    intake_report: IntakeReport,
    triage_result: TriageResult,
    ledger: EvidenceLedger,
    cur_graph: DependencyGraph,
    already_searched_terms: set[str],
    trace: list[TraceEntry],
    mask_session: MaskSession,
    *,
    max_searches_per_iteration: int,
    loop: int = 1,
) -> tuple[int, bool, str | None]:
    """Run one bounded widening pass: older commits on same path + one more upstream hop."""
    before_non_empty = {
        ev.id for ev in ledger.all() if ev.kind != "empty_result"
    }
    flagged_ids = {f.evidence_id for f in ledger.injection_flags()}
    unflagged_evidence = [ev for ev in ledger.all() if ev.id not in flagged_ids]

    anchor_nodes: list[str] = []
    if (
        triage_result.first_affected_component
        and triage_result.first_affected_component.lower() != "unknown"
    ):
        for cand in cur_graph.resolve(triage_result.first_affected_component):
            if cand.reason in ("exact", "last_segment") and cand.node not in anchor_nodes:
                anchor_nodes.append(cand.node)
    flagged_sig_ids = {f.evidence_id for f in intake_report.signal_injection_flags}
    for sig in intake_report.signals:
        if sig.id in flagged_sig_ids:
            continue
        for tok in _TOKEN_RE.findall(f"{sig.source} {sig.summary}"):
            for cand in cur_graph.resolve(tok):
                if cand.reason in ("exact", "last_segment") and cand.node not in anchor_nodes:
                    anchor_nodes.append(cand.node)

    upstream_nodes: list[str] = []
    for anchor in anchor_nodes:
        for up_node in cur_graph.upstream(anchor):
            if up_node not in upstream_nodes:
                upstream_nodes.append(up_node)

    # 1. Older commits on the same path via available git source(s).
    git_sources = sorted(
        name for name in inv_broker._sources if name == "git" or name.startswith("git_")
    )
    if git_sources:
        hint_tokens = {
            tok.lower()
            for tok in [*already_searched_terms, *anchor_nodes, *upstream_nodes]
            if len(tok) >= 3
        }
        if (
            triage_result.first_affected_component
            and triage_result.first_affected_component.lower() != "unknown"
        ):
            hint_tokens.add(triage_result.first_affected_component.lower())
        git_paths_set: set[str] = set()
        for ev in unflagged_evidence:
            if ev.kind == "git_commit":
                for gp in _extract_git_paths(ev):
                    git_paths_set.add(gp)
        git_paths = sorted(
            git_paths_set,
            key=lambda p: (
                0 if any(tok in p.lower() or p.lower().rsplit("/", 1)[-1].split(".")[0] in tok for tok in hint_tokens) else 1,
                p,
            ),
        )
        for gsrc in git_sources:
            for gp in git_paths[:max_searches_per_iteration]:
                try:
                    execute_broker_proposal(
                        inv_broker,
                        ledger,
                        BrokerProposal(
                            verb="list",
                            source=gsrc,
                            op="log",
                            path=gp,
                            flags=["-p"],
                            limit=50,
                        ),
                        trace,
                        mask_session,
                        loop=loop,
                    )
                except BrokerBudgetExceeded as exc:
                    return 0, True, f"broker budget exhausted: {exc}"

    # 2. One more upstream hop from signal/first-affected components.
    widened_terms: list[str] = []
    seen_terms = set(already_searched_terms)

    def _add_term(term: str) -> None:
        clean = term.strip()
        if not clean or clean.startswith("-") or "\x00" in clean:
            return
        low = clean.lower()
        if low in seen_terms:
            return
        seen_terms.add(low)
        widened_terms.append(clean)

    for up_node in upstream_nodes:
        _add_term(up_node)

    for term in widened_terms[:max_searches_per_iteration]:
        try:
            execute_broker_proposal(
                inv_broker,
                ledger,
                BrokerProposal(verb="search", source="files", query=term),
                trace,
                mask_session,
                loop=loop,
            )
        except BrokerBudgetExceeded as exc:
            return 0, True, f"broker budget exhausted: {exc}"

    # Also search any deferred/partially-read files if budget remains. One
    # grounded multi-term search per file reaches late lines beyond the prefix.
    deferred_terms: list[str] = []
    seen_dt: set[str] = set()
    for cand in [
        *anchor_nodes,
        *upstream_nodes,
        *sorted(already_searched_terms),
        *widened_terms,
    ]:
        low = cand.strip().lower()
        if low and low not in seen_dt and len(low) >= 3 and not cand.startswith("-"):
            seen_dt.add(low)
            deferred_terms.append(cand.strip())
    for ev in unflagged_evidence:
        for m in re.finditer(r'"(?:task|job_name|component|service)"\s*:\s*"([^"]+)"', ev.content):
            low = m.group(1).strip().lower()
            if low and low not in seen_dt and len(low) >= 3:
                seen_dt.add(low)
                deferred_terms.append(m.group(1).strip())
    deferred_terms = deferred_terms[:8]
    sqlite_deferred_paths = set(intake_report.sqlite_sources)
    for def_entry in intake_report.deferred[:max_searches_per_iteration]:
        ok_p, _ = validate_relative_path(def_entry.path)
        if (
            not ok_p
            or def_entry.path.endswith("/.git")
            or def_entry.path in sqlite_deferred_paths
            or def_entry.path.endswith((".sqlite", ".sqlite3", ".db"))
        ):
            continue
        if not deferred_terms:
            continue
        try:
            execute_broker_proposal(
                inv_broker,
                ledger,
                BrokerProposal(
                    verb="search",
                    source="files",
                    path=def_entry.path,
                    query=deferred_terms,
                ),
                trace,
                mask_session,
                loop=loop,
            )
        except BrokerBudgetExceeded as exc:
            return 0, True, f"broker budget exhausted: {exc}"

    after_non_empty = {
        ev.id for ev in ledger.all() if ev.kind != "empty_result"
    }
    new_count = len(after_non_empty - before_non_empty)
    return new_count, False, None


def _build_hypothesis_models(
    hypotheses: Sequence[Hypothesis],
    evaluations: Sequence[HypothesisEvaluation],
) -> tuple[Hypothesis, ...]:
    eval_by_id = {e.hypothesis_id: e for e in evaluations}
    out: list[Hypothesis] = []
    for hyp in hypotheses:
        ev = eval_by_id.get(hyp.id)
        if ev is None:
            out.append(hyp)
            continue
        if ev.verdict == "supports" and ev.evidence_id is not None:
            out.append(
                Hypothesis(
                    id=hyp.id,
                    statement=hyp.statement,
                    status="supported",
                    supporting_evidence_ids=[ev.evidence_id],
                    cause_kind=hyp.cause_kind,
                )
            )
        elif ev.verdict == "refutes" and ev.evidence_id is not None:
            out.append(
                Hypothesis(
                    id=hyp.id,
                    statement=hyp.statement,
                    status="rejected",
                    refuting_evidence_ids=[ev.evidence_id],
                    cause_kind=hyp.cause_kind,
                )
            )
        else:
            out.append(Hypothesis(id=hyp.id, statement=hyp.statement, status="open", cause_kind=hyp.cause_kind))
    return tuple(out)


def investigate(
    bundle_root: str | Path,
    triage_result: TriageResult,
    intake_report: IntakeReport,
    ledger: EvidenceLedger,
    playbooks: dict[str, Playbook],
    client: GovernedClient | None,
    mask_session: MaskSession,
    *,
    graph: DependencyGraph | None = None,
    repo_root: str | Path | None = None,
    broker: ReadOnlyBroker | None = None,
    max_broker_calls: int = DEFAULT_MAX_INVESTIGATION_CALLS,
    max_searches_per_iteration: int = DEFAULT_MAX_SEARCHES_PER_ITERATION,
    change_window: timedelta = DEFAULT_CHANGE_WINDOW,
    mixed_tz_window: timedelta = DEFAULT_MIXED_TZ_WINDOW,
    clock: Clock | None = None,
    wall_clock_fn: Callable[[], float] | None = None,
) -> InvestigationResult:
    """Run grounded investigation retrieval, widening (max 1), and hypothesis evaluation."""
    now_fn = wall_clock_fn or time.monotonic
    t0 = now_fn()

    calls_before = client.usage.calls if client is not None else 0
    in_tok_before = client.usage.input_tokens if client is not None else 0
    out_tok_before = client.usage.output_tokens if client is not None else 0

    inv_broker = broker or _build_investigation_broker(
        Path(bundle_root),
        intake_report,
        mask_session,
        repo_root=repo_root,
        max_calls=max_broker_calls,
        clock=clock,
    )

    cur_graph = graph if graph is not None else build_graph(ledger.all())
    timeline, _ = build_timeline(ledger.all())
    trace: list[TraceEntry] = []

    cands, window_hours, focus_ts = _compute_change_window_and_candidates(
        intake_report.signals,
        ledger,
        cur_graph,
        timeline,
        trace,
        mask_session,
        component=triage_result.first_affected_component,
        default_window=change_window,
        mixed_tz_window=mixed_tz_window,
    )
    if cands:
        _record_trace(
            trace,
            "change_candidates",
            f"Found {len(cands)} change candidate(s) within {window_hours:.1f}h window.",
            mask_session,
            evidence_ids=[eid for c in cands for eid in c.event.evidence_ids],
        )

    grounded_terms = extract_grounded_search_terms(
        intake_report.signals,
        ledger,
        cur_graph,
        intake_report=intake_report,
        max_terms=max_searches_per_iteration,
    )
    _record_trace(
        trace,
        "grounded_terms",
        f"Selected {len(grounded_terms)} grounded search term(s): {list(grounded_terms)}",
        mask_session,
    )

    stop_status: Literal["COMPLETE", "PARTIAL"] = "COMPLETE"
    stop_reason = "investigation completed"
    loops: list[LoopRecord] = []
    evaluations: list[HypothesisEvaluation] = []

    for term in grounded_terms:
        try:
            execute_broker_proposal(
                inv_broker,
                ledger,
                BrokerProposal(verb="search", source="files", query=term),
                trace,
                mask_session,
                loop=0,
            )
        except BrokerBudgetExceeded as exc:
            stop_status = "PARTIAL"
            stop_reason = f"broker budget exhausted: {exc}"
            _record_trace(trace, "budget_exhausted", stop_reason, mask_session, loop=0)
            break

    cur_graph = build_graph(ledger.all())
    timeline, _ = build_timeline(ledger.all())
    hypotheses = generate_hypotheses(
        triage_result,
        intake_report.signals,
        ledger,
        cur_graph,
        playbooks,
    )
    _record_trace(
        trace,
        "generate_hypotheses",
        f"Generated {len(hypotheses)} deterministic hypothesis candidate(s).",
        mask_session,
        loop=0,
    )

    def _mixed_tz_present() -> bool:
        ev_all = ledger.all()
        chg_ids = {ev.id for ev in ev_all if _is_change_like(ev)}
        cavs = ordering_caveats(ev_all, focus_ts=focus_ts, focus_ids=chg_ids)
        return any("Mixed timezone basis" in c for c in cavs)

    if stop_status == "COMPLETE" and client is not None and hypotheses:
        eval_change_ids = {eid for c in cands for eid in c.event.evidence_ids}
        first_fail_ts = _earliest_failure_ts(
            intake_report.signals,
            ledger,
            cur_graph,
            component=triage_result.first_affected_component,
        )
        evaluations, llm_budget_hit, llm_budget_reason = evaluate_hypotheses(
            hypotheses,
            intake_report.signals,
            ledger,
            cur_graph,
            client,
            mask_session,
            first_failure_ts=first_fail_ts,
            has_mixed_tz_caveat=_mixed_tz_present(),
            change_candidate_ids=eval_change_ids,
            trace=trace,
            loop=0,
        )
        if llm_budget_hit:
            stop_status = "PARTIAL"
            stop_reason = llm_budget_reason or "LLM budget exhausted"
        else:
            supported_evals = [e for e in evaluations if e.verdict == "supports"]
            if len(supported_evals) == 1:
                stop_reason = "supported hypothesis found with others refuted or inconclusive"
            else:
                # At most ONE widening iteration.
                widen_reason = (
                    "no supported hypothesis found after initial evaluation"
                    if not supported_evals
                    else "multiple supported hypotheses; widening for disambiguation"
                )
                loops.append(
                    LoopRecord(
                        from_step="evaluate_hypotheses",
                        to_step="widen_retrieval",
                        reason=widen_reason,
                    )
                )
                _record_trace(
                    trace,
                    "widen_retrieval",
                    f"Starting single widening iteration: {widen_reason}",
                    mask_session,
                    loop=1,
                )
                new_count, widen_budget_hit, widen_budget_reason = _widen_retrieval(
                    inv_broker,
                    intake_report,
                    triage_result,
                    ledger,
                    cur_graph,
                    {t.lower() for t in grounded_terms},
                    trace,
                    mask_session,
                    max_searches_per_iteration=max_searches_per_iteration,
                    loop=1,
                )
                if widen_budget_hit:
                    stop_status = "PARTIAL"
                    stop_reason = widen_budget_reason or "broker budget exhausted during widening"
                elif new_count == 0:
                    stop_reason = "no new evidence found during widening"
                    _record_trace(
                        trace,
                        "stop_widening",
                        stop_reason,
                        mask_session,
                        loop=1,
                    )
                else:
                    cur_graph = build_graph(ledger.all())
                    timeline, _ = build_timeline(ledger.all())
                    first_fail_ts = _earliest_failure_ts(
                        intake_report.signals,
                        ledger,
                        cur_graph,
                        component=triage_result.first_affected_component,
                    )
                    evaluations, llm_budget_hit_2, llm_budget_reason_2 = evaluate_hypotheses(
                        hypotheses,
                        intake_report.signals,
                        ledger,
                        cur_graph,
                        client,
                        mask_session,
                        first_failure_ts=first_fail_ts,
                        has_mixed_tz_caveat=_mixed_tz_present(),
                        change_candidate_ids=eval_change_ids,
                        trace=trace,
                        loop=1,
                    )
                    if llm_budget_hit_2:
                        stop_status = "PARTIAL"
                        stop_reason = llm_budget_reason_2 or "LLM budget exhausted during widening"
                    else:
                        supported_after = [e for e in evaluations if e.verdict == "supports"]
                        if len(supported_after) == 1:
                            stop_reason = "supported hypothesis found with others refuted or inconclusive"
                        else:
                            stop_reason = "max widening iterations (1) reached"

    change_cand_ids = {eid for c in cands for eid in c.event.evidence_ids}
    first_fail_for_rank = _earliest_failure_ts(
        intake_report.signals,
        ledger,
        cur_graph,
        component=triage_result.first_affected_component,
    )
    (
        final_hypotheses,
        discriminated_evals,
        hyp_scores,
        supported_hyp_id,
        hyp_notes,
    ) = discriminate_hypotheses(
        hypotheses,
        evaluations,
        ledger,
        cur_graph,
        first_affected_component=triage_result.first_affected_component,
        change_candidate_ids=change_cand_ids,
        first_failure_ts=first_fail_for_rank,
    )
    for h_note in hyp_notes:
        _record_trace(trace, "discriminate_hypotheses", h_note, mask_session, loop=len(loops))
    ordering_risks = tuple(
        e.ordering_risk for e in discriminated_evals if e.ordering_risk is not None
    )
    missing_evidence = compute_missing_evidence(
        triage_result,
        playbooks,
        ledger,
        cur_graph,
        intake_report=intake_report,
    )

    comp = triage_result.first_affected_component
    if comp and comp.lower() != "unknown":
        dep_trace = cur_graph.to_dependency_trace(comp)[0]
        # Also trace upstream from the symptom node(s) named by signals so a
        # cause far upstream of the symptom still appears in the chain.
        symptom_up: list[str] = []
        for sig in intake_report.signals:
            for tok in _TOKEN_RE.findall(f"{sig.source} {sig.summary}"):
                for cand in cur_graph.resolve(tok):
                    if cand.reason in ("exact", "last_segment") and cand.node != comp:
                        for up_node in cur_graph.upstream(cand.node, depth=4):
                            if up_node not in symptom_up and up_node not in dep_trace.upstream:
                                symptom_up.append(up_node)
        if symptom_up:
            dep_trace = DependencyTrace(
                upstream=[*dep_trace.upstream, *symptom_up],
                downstream=list(dep_trace.downstream),
            )
    else:
        dep_trace = DependencyTrace()

    calls_after = client.usage.calls if client is not None else 0
    in_tok_after = client.usage.input_tokens if client is not None else 0
    out_tok_after = client.usage.output_tokens if client is not None else 0
    wall_s = max(0.0, now_fn() - t0)

    return InvestigationResult(
        status=stop_status,
        stop_reason=_mask_and_cap(stop_reason, mask_session),
        hypotheses=final_hypotheses,
        evaluations=discriminated_evals,
        hypothesis_scores=hyp_scores,
        hypothesis_notes=hyp_notes,
        supported_hypothesis_id=supported_hyp_id,
        loops=tuple(loops),
        missing_evidence=missing_evidence,
        ordering_risks=ordering_risks,
        change_candidate_window_hours=window_hours,
        search_terms_used=grounded_terms,
        trace=tuple(trace),
        intake_broker_calls=intake_report.tool_call_count,
        investigation_broker_calls=inv_broker.tool_call_count,
        broker_blocked_calls=inv_broker.blocked_count,
        model_calls=max(0, calls_after - calls_before),
        input_tokens=max(0, in_tok_after - in_tok_before),
        output_tokens=max(0, out_tok_after - out_tok_before),
        wall_clock_seconds=wall_s,
        dependency_trace=dep_trace,
        timeline=tuple(timeline),
        audit_log=inv_broker.audit_log(),
    )
