"""Read-only triage node backed by GovernedClient and deterministic validation."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any, Literal, Sequence

from pydantic import BaseModel, ConfigDict, Field, create_model

from agent.context import TriageContext
from agent.ledger import EvidenceLedger
from agent.playbooks import Playbook
from agent.schemas import IncidentSummary, Signal
from graph.dependency import DependencyGraph
from llm.client import GovernedClient
from llm.prompting import load_prompt_template
from llm.types import (
    BudgetExceeded,
    ContextTooLarge,
    EgressBlocked,
    InvalidModelOutput,
    ModelMessage,
    ModelRequest,
    ProviderError,
)
from safety.envelope import wrap_untrusted
from safety.masker import MaskSession, mask_text

MAX_FREE_TEXT_LEN = 300
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SEVERITY_VALUES = ("critical", "high", "medium", "low", "none", "unknown")


def _clean_model_text(text: str | None, session: MaskSession, max_len: int = MAX_FREE_TEXT_LEN) -> str:
    if not text:
        return ""
    stripped = _CONTROL_CHARS_RE.sub("", text).strip()
    masked, _ = mask_text(stripped, session)
    if len(masked) > max_len:
        return masked[: max_len - 3] + "..."
    return masked


class GroupingCandidate(BaseModel):
    """Code-computed candidate group of signals sharing an upstream node."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    signal_ids: tuple[str, ...]
    shared_upstream_nodes: tuple[str, ...]
    evidence_ids: tuple[str, ...]


class TriageResult(BaseModel):
    """Validated, masked triage output (or explicit undetermined fallback)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    is_real_incident: bool
    real_vs_false_reason: str
    failure_domain: str
    runner_up_domain: str | None = None
    severity: Literal["critical", "high", "medium", "low", "none", "unknown"]
    severity_justification: str
    first_affected_component: str | None = None
    component_verified: bool = False
    grouped_signal_ids: tuple[str, ...] = ()
    grouping_reason: str = ""
    playbook_ids: tuple[str, ...] = ("generic_fallback",)
    evidence_ids: tuple[str, ...] = ()
    severity_evidence_ids: tuple[str, ...] = ()
    missing_information: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    fallback_reason: str | None = None


def build_triage_output_model(playbook_ids: Sequence[str]) -> type[BaseModel]:
    """Build a strict Pydantic ``TriageOutput`` schema with a dynamic ``failure_domain`` enum."""
    domain_values = tuple(sorted(set(playbook_ids))) + ("none", "other")
    domain_literal = Literal[domain_values]  # type: ignore[valid-type]
    sev_literal = Literal[_SEVERITY_VALUES]  # type: ignore[valid-type]

    return create_model(
        "TriageOutput",
        __config__=ConfigDict(extra="forbid"),
        is_real_incident=(bool, ...),
        real_vs_false_reason=(str, ...),
        failure_domain=(domain_literal, ...),
        other_label=(str | None, None),
        runner_up_domain=(str | None, None),
        severity=(sev_literal, ...),
        severity_justification=(str, ...),
        first_affected_component=(str | None, None),
        grouped_signal_ids=(list[str], Field(default_factory=list)),
        grouping_reason=(str, ""),
        playbook_ids=(list[str], Field(default_factory=list, max_length=2)),
        evidence_ids=(list[str], Field(default_factory=list)),
        severity_evidence_ids=(list[str], Field(default_factory=list)),
        missing_information=(list[str], Field(default_factory=list)),
    )


def _format_playbook_catalog(playbooks: dict[str, Playbook]) -> str:
    lines: list[str] = []
    for class_id in sorted(playbooks):
        pb = playbooks[class_id]
        symptoms = "; ".join(pb.typical_symptoms[:3])
        confused = ""
        if pb.commonly_confused_with:
            notes = "; ".join(
                f"{c.class_id} ({c.how_to_tell_apart})" for c in pb.commonly_confused_with
            )
            confused = f" | Confused with: {notes}"
        lines.append(f"- {pb.class_id}: {pb.description} | Symptoms: {symptoms}{confused}")
    return "\n".join(lines)


def compute_grouping_candidates(
    signals: Sequence[Signal],
    graph: DependencyGraph | None,
    *,
    window: timedelta = timedelta(minutes=30),
) -> tuple[GroupingCandidate, ...]:
    """Find signals within ``window`` sharing an upstream node in ``graph``."""
    if graph is None or len(signals) < 2:
        return ()

    resolved_by_sig: dict[str, str] = {}
    for sig in signals:
        for token in re.findall(r"[A-Za-z0-9_.:/-]{3,}", f"{sig.source} {sig.summary}"):
            cands = graph.resolve(token)
            if len(cands) == 1 and cands[0].reason in ("exact", "last_segment"):
                resolved_by_sig[sig.id] = cands[0].node
                break

    if len(resolved_by_sig) < 2:
        return ()

    # Group signals whose timestamps are all within ``window`` of the earliest.
    timed = [s for s in signals if s.id in resolved_by_sig and s.timestamp is not None]
    if len(timed) < 2:
        candidates_sigs = [s for s in signals if s.id in resolved_by_sig]
    else:
        min_ts = min(s.timestamp for s in timed if s.timestamp is not None)
        candidates_sigs = [
            s for s in timed if s.timestamp is not None and (s.timestamp - min_ts) <= window
        ]
    if len(candidates_sigs) < 2:
        return ()

    nodes = sorted({resolved_by_sig[s.id] for s in candidates_sigs})
    if len(nodes) < 2:
        return ()

    shared = graph.shared_upstream(nodes)
    if not shared:
        return ()

    ev_ids = sorted({eid for anc in shared for eid in anc.evidence_ids})
    return (
        GroupingCandidate(
            signal_ids=tuple(sorted(s.id for s in candidates_sigs)),
            shared_upstream_nodes=tuple(anc.node for anc in shared),
            evidence_ids=tuple(ev_ids),
        ),
    )


def _verify_component(
    component: str | None,
    signals: Sequence[Signal],
    ledger: EvidenceLedger,
    graph: DependencyGraph | None,
) -> tuple[bool, str | None]:
    if not component:
        return False, None
    comp_low = component.lower()
    if graph is not None:
        cands = graph.resolve(component)
        if any(c.reason in ("exact", "last_segment") for c in cands):
            return True, None
    for sig in signals:
        if comp_low in sig.source.lower() or comp_low in sig.summary.lower():
            return True, None
    for ev in ledger.all():
        if comp_low in ev.content.lower() or comp_low in str(ev.metadata.get("component", "")).lower():
            return True, None
    return False, f"first_affected_component {component!r} was not verified in graph, signals, or evidence"


def _undetermined_fallback(reason: str) -> TriageResult:
    return TriageResult(
        is_real_incident=True,
        real_vs_false_reason=reason[:MAX_FREE_TEXT_LEN],
        failure_domain="other:undetermined",
        runner_up_domain=None,
        severity="unknown",
        severity_justification="not available in evidence (triage fell back)",
        first_affected_component=None,
        component_verified=False,
        grouped_signal_ids=(),
        grouping_reason="",
        playbook_ids=("generic_fallback",),
        evidence_ids=(),
        severity_evidence_ids=(),
        missing_information=("Complete triage output could not be validated",),
        notes=(f"fallback: {reason}",),
        fallback_reason=reason,
    )


def _semantic_errors(
    parsed: BaseModel,
    valid_ev_ids: set[str],
    valid_sig_ids: set[str],
    valid_playbooks: set[str],
) -> list[str]:
    errs: list[str] = []
    if parsed.failure_domain == "other":  # type: ignore[attr-defined]
        other_label = parsed.other_label  # type: ignore[attr-defined]
        if not isinstance(other_label, str) or not other_label.strip():
            errs.append("other_label: required_when_failure_domain_is_other")
    for eid in parsed.evidence_ids:  # type: ignore[attr-defined]
        if eid not in valid_ev_ids:
            errs.append("evidence_ids: unknown_evidence_id")
            break
    for eid in parsed.severity_evidence_ids:  # type: ignore[attr-defined]
        if eid not in valid_ev_ids:
            errs.append("severity_evidence_ids: unknown_evidence_id")
            break
    for sid in parsed.grouped_signal_ids:  # type: ignore[attr-defined]
        if sid not in valid_sig_ids:
            errs.append("grouped_signal_ids: unknown_signal_id")
            break
    for pid in parsed.playbook_ids:  # type: ignore[attr-defined]
        if pid not in valid_playbooks:
            errs.append("playbook_ids: unknown_playbook_id")
            break
    return errs


def _finalize_result(
    parsed: BaseModel,
    *,
    signals: Sequence[Signal],
    ledger: EvidenceLedger,
    mask_session: MaskSession,
    graph: DependencyGraph | None,
) -> TriageResult:
    flagged_ids = {f.evidence_id for f in ledger.injection_flags()}
    notes: list[str] = []

    raw_domain: str = parsed.failure_domain  # type: ignore[attr-defined]
    other_label = _clean_model_text(parsed.other_label, mask_session)  # type: ignore[attr-defined]
    final_domain = f"other:{other_label}" if raw_domain == "other" and other_label else raw_domain

    is_real: bool = parsed.is_real_incident  # type: ignore[attr-defined]
    ev_ids = tuple(parsed.evidence_ids)  # type: ignore[attr-defined]
    sev_ev_ids = tuple(parsed.severity_evidence_ids)  # type: ignore[attr-defined]
    severity: str = parsed.severity  # type: ignore[attr-defined]
    sev_just = _clean_model_text(parsed.severity_justification, mask_session)  # type: ignore[attr-defined]
    real_reason = _clean_model_text(parsed.real_vs_false_reason, mask_session)  # type: ignore[attr-defined]
    group_reason = _clean_model_text(parsed.grouping_reason, mask_session)  # type: ignore[attr-defined]
    raw_comp = _clean_model_text(parsed.first_affected_component, mask_session) or None  # type: ignore[attr-defined]

    # False-alarm verdict MUST cite at least one unflagged evidence ID.
    if not is_real:
        unflagged_cited = [eid for eid in ev_ids if eid not in flagged_ids]
        if not unflagged_cited:
            is_real = True
            notes.append(
                "overridden: false-alarm verdict cited no unflagged evidence; kept as real incident"
            )

    # Severity justification relying ONLY on flagged evidence -> unknown.
    sev_check_ids = sev_ev_ids if sev_ev_ids else ev_ids
    if sev_check_ids and all(eid in flagged_ids for eid in sev_check_ids):
        if severity != "unknown":
            notes.append(
                "overridden: severity relied only on flagged evidence; replaced with unknown"
            )
        severity = "unknown"
        sev_just = "not available in evidence (cited evidence was flagged for injection)"

    comp_verified, comp_note = _verify_component(raw_comp, signals, ledger, graph)
    if comp_note:
        notes.append(comp_note)

    playbooks_chosen = tuple(parsed.playbook_ids) or ("generic_fallback",)  # type: ignore[attr-defined]
    missing_info = tuple(
        _clean_model_text(m, mask_session) for m in parsed.missing_information  # type: ignore[attr-defined]
    )

    return TriageResult(
        is_real_incident=is_real,
        real_vs_false_reason=real_reason,
        failure_domain=final_domain,
        runner_up_domain=_clean_model_text(parsed.runner_up_domain, mask_session) or None,  # type: ignore[attr-defined]
        severity=severity,  # type: ignore[arg-type]
        severity_justification=sev_just or "not available in evidence",
        first_affected_component=raw_comp,
        component_verified=comp_verified,
        grouped_signal_ids=tuple(parsed.grouped_signal_ids),  # type: ignore[attr-defined]
        grouping_reason=group_reason,
        playbook_ids=playbooks_chosen,
        evidence_ids=ev_ids,
        severity_evidence_ids=sev_ev_ids,
        missing_information=missing_info,
        notes=tuple(notes),
    )


def triage(
    signals: Sequence[Signal],
    context: TriageContext,
    playbooks: dict[str, Playbook],
    client: GovernedClient,
    *,
    ledger: EvidenceLedger,
    mask_session: MaskSession,
    graph: DependencyGraph | None = None,
    grouping_window: timedelta = timedelta(minutes=30),
) -> TriageResult:
    """Run one governed triage call with deterministic validation and safe fallback."""
    system_prompt, _ = load_prompt_template("triage.txt")
    output_model = build_triage_output_model(list(playbooks.keys()))
    valid_ev_ids = {ev.id for ev in ledger.all()}
    valid_sig_ids = {sig.id for sig in signals}
    valid_playbooks = set(playbooks.keys())

    grouping_cands = compute_grouping_candidates(signals, graph, window=grouping_window)
    catalog_text = _format_playbook_catalog(playbooks)
    group_text = ""
    if grouping_cands:
        lines = [
            f"- Candidate group signals={list(g.signal_ids)} shared_upstream={list(g.shared_upstream_nodes)} evidence={list(g.evidence_ids)}"
            for g in grouping_cands
        ]
        group_text = "\n\n## GROUPING CANDIDATES\n" + wrap_untrusted(
            "GROUPING", "graph.shared_upstream", "\n".join(lines)
        )

    user_content = f"## PLAYBOOKS\n{catalog_text}{group_text}\n\n{context.prompt_body}"
    base_messages = [ModelMessage(role="user", content=user_content)]

    def _ask(messages: list[ModelMessage]) -> BaseModel:
        req = ModelRequest(
            system=system_prompt,
            messages=messages,
            max_output_tokens=1024,
            response_schema=output_model,
            purpose="triage",
        )
        resp = client.complete(req)
        if resp.parsed is None:
            raise InvalidModelOutput("Triage response had no parsed structured output")
        return resp.parsed

    try:
        parsed = _ask(base_messages)
        errs = _semantic_errors(parsed, valid_ev_ids, valid_sig_ids, valid_playbooks)
        if errs:
            retry_msg = (
                "Your previous response had validation errors (location: type): "
                + "; ".join(errs)
                + ". Return only valid JSON citing real IDs from the ledger."
            )
            parsed = _ask([*base_messages, ModelMessage(role="user", content=retry_msg)])
            errs2 = _semantic_errors(parsed, valid_ev_ids, valid_sig_ids, valid_playbooks)
            if errs2:
                return _undetermined_fallback(f"semantic validation failed after retry: {'; '.join(errs2)}")
    except (BudgetExceeded, ContextTooLarge, EgressBlocked, InvalidModelOutput, ProviderError) as exc:
        return _undetermined_fallback(f"{type(exc).__name__}: {exc}")

    return _finalize_result(
        parsed,
        signals=signals,
        ledger=ledger,
        mask_session=mask_session,
        graph=graph,
    )


def to_incident_summary(
    result: TriageResult,
    signals: Sequence[Signal],
    *,
    incident_id: str = "INC-001",
    title: str | None = None,
) -> IncidentSummary:
    """Convert a validated ``TriageResult`` into ``agent.schemas.IncidentSummary``."""
    summary_title = title or (signals[0].summary[:120] if signals else "Incident triage")
    return IncidentSummary(
        id=incident_id,
        title=summary_title,
        is_real_incident=result.is_real_incident,
        failure_domain=result.failure_domain,
        runner_up_domain=result.runner_up_domain,
        severity=result.severity,
        severity_justification=result.severity_justification,
        first_affected_component=result.first_affected_component,
        grouped_signal_ids=list(result.grouped_signal_ids),
        signals=list(signals),
    )
