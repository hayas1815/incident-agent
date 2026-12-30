"""Read-only triage node backed by GovernedClient and deterministic validation."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Literal, Sequence

from pydantic import BaseModel, ConfigDict, Field, create_model

from agent.context import TriageContext
from agent.ledger import EvidenceLedger
from agent.playbooks import Playbook
from adapters.semantics import (
    component_names,
    identifier_variants,
    is_anomaly_evidence,
    is_change_evidence,
    is_failure_evidence,
    is_recovery_evidence,
    structured_maintenance_windows,
)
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
MAX_EVIDENCE_IDS = 8
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SEVERITY_VALUES = ("critical", "high", "medium", "low", "none", "unknown")
_LOG_LINE_COMP_RE = re.compile(
    r"(?m)\b(?:WARN|WARNING|ERROR|FATAL|CRITICAL)\s+([A-Za-z0-9_.-]{2,64})\b"
)
_EV_ID_RE = re.compile(r"\bE-\d+\b")
_SLA_TERM_RE = re.compile(r"(?i)\b(?:sla|slo|service[- ]level)\b")
_COMP_TOKEN_RE = re.compile(r"[A-Za-z0-9_.:/-]{3,}")


def _truncate_word_boundary(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    cutoff = max(0, max_len - 3)
    window = text[:cutoff]
    if cutoff < len(text) and not text[cutoff].isspace():
        last_space = window.rfind(" ")
        if last_space > 0:
            window = window[:last_space]
    return window.rstrip() + "..."


def _clean_model_text(
    text: str | None,
    session: MaskSession,
    max_len: int = MAX_FREE_TEXT_LEN,
) -> str:
    if not text:
        return ""
    stripped = _CONTROL_CHARS_RE.sub("", text).strip()
    masked, _ = mask_text(stripped, session)
    return _truncate_word_boundary(masked, max_len)


class GroupingCandidate(BaseModel):
    """Code-computed candidate group of signals sharing an upstream node."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    signal_ids: tuple[str, ...]
    shared_upstream_nodes: tuple[str, ...]
    evidence_ids: tuple[str, ...]


class FirstFailureCandidate(BaseModel):
    """Code-computed earliest error component connected to a signal."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    component: str
    earliest_error_ts: datetime | None = None
    evidence_ids: tuple[str, ...] = ()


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
    """Build a strict Pydantic ``TriageOutput`` schema (``playbook_ids`` derived by code)."""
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
        reject_grouping=(bool, False),
        reject_grouping_reason=(str, ""),
        evidence_ids=(list[str], Field(default_factory=list)),
        severity_evidence_ids=(list[str], Field(default_factory=list)),
        missing_information=(list[str], Field(default_factory=list)),
    )


def _derive_playbook_ids(
    failure_domain: str,
    runner_up_domain: str | None,
    playbooks: dict[str, Playbook],
) -> tuple[str, ...]:
    if failure_domain in ("none", "other") or failure_domain.startswith("other:"):
        return ("generic_fallback",)
    chosen: list[str] = []
    if failure_domain in playbooks:
        chosen.append(failure_domain)
    if (
        runner_up_domain
        and runner_up_domain in playbooks
        and runner_up_domain not in chosen
        and len(chosen) < 2
    ):
        chosen.append(runner_up_domain)
    if not chosen:
        return ("generic_fallback",)
    return tuple(chosen)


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


def _node_has_supporting_evidence(node: str, ledger: EvidenceLedger) -> tuple[bool, set[str]]:
    """Return True if ``node`` appears in ledger as an error, change, or config event."""
    tokens = identifier_variants(node.lower())
    ev_ids: set[str] = set()
    for ev in ledger.all():
        ref_low = str(ev.metadata.get("reference", "")).lower()
        comp_low = str(ev.metadata.get("component", "")).lower()
        content_low = ev.content.lower()
        if not any(tok in ref_low or tok in comp_low or tok in content_low for tok in tokens):
            continue
        if is_change_evidence(ev) or is_anomaly_evidence(ev):
            ev_ids.add(ev.id)
    return bool(ev_ids), ev_ids


def compute_grouping_candidates(
    signals: Sequence[Signal],
    graph: DependencyGraph | None,
    *,
    ledger: EvidenceLedger | None = None,
    window: timedelta = timedelta(minutes=30),
) -> tuple[GroupingCandidate, ...]:
    """Find signals within ``window`` sharing an upstream node with supporting evidence."""
    if graph is None or len(signals) < 2:
        return ()

    resolved_by_sig: dict[str, str] = {}
    for sig in signals:
        for token in _COMP_TOKEN_RE.findall(f"{sig.source} {sig.summary}"):
            cands = graph.resolve(token)
            if len(cands) == 1 and cands[0].reason in ("exact", "last_segment"):
                resolved_by_sig[sig.id] = cands[0].node
                break

    if len(resolved_by_sig) < 2:
        return ()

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

    supported_nodes: list[str] = []
    ev_ids: set[str] = set()
    for anc in shared:
        if ledger is None:
            supported_nodes.append(anc.node)
            ev_ids.update(anc.evidence_ids)
        else:
            ok, support_ids = _node_has_supporting_evidence(anc.node, ledger)
            if ok:
                supported_nodes.append(anc.node)
                ev_ids.update(anc.evidence_ids)
                ev_ids.update(support_ids)

    if not supported_nodes:
        return ()

    return (
        GroupingCandidate(
            signal_ids=tuple(sorted(s.id for s in candidates_sigs)),
            shared_upstream_nodes=tuple(supported_nodes),
            evidence_ids=tuple(sorted(ev_ids)),
        ),
    )


def _extract_anomaly_entries(ev) -> list[tuple[str, datetime | None]]:
    """Return ``(component, line_or_ev_timestamp)`` pairs from anomaly evidence."""
    from adapters.timestamps import parse_timestamp_in_line

    entries: list[tuple[str, datetime | None]] = []
    if is_anomaly_evidence(ev):
        for comp in component_names(ev):
            entries.append((comp, ev.timestamp))

    for line in ev.content.splitlines():
        m = _LOG_LINE_COMP_RE.search(line)
        if not m:
            continue
        parsed = parse_timestamp_in_line(line)
        ts = parsed[0] if parsed is not None else ev.timestamp
        entries.append((m.group(1).strip(), ts))
    return entries


def compute_first_failure_candidates(
    signals: Sequence[Signal],
    ledger: EvidenceLedger,
    graph: DependencyGraph | None,
    *,
    limit: int = 3,
) -> tuple[FirstFailureCandidate, ...]:
    """Find top anomaly (WARN/ERROR/FATAL/CRITICAL/failed run) components connected to signals."""
    allowed_nodes: set[str] = set()
    sig_text_tokens: set[str] = set()

    for sig in signals:
        for token in _COMP_TOKEN_RE.findall(f"{sig.source} {sig.summary}"):
            sig_text_tokens.add(token.lower())
            if graph is not None:
                cands = graph.resolve(token)
                if len(cands) == 1 and cands[0].reason in ("exact", "last_segment"):
                    node = cands[0].node
                    allowed_nodes.add(node)
                    allowed_nodes.update(graph.upstream(node))
                    allowed_nodes.update(graph.downstream(node))

    by_comp: dict[str, tuple[datetime | None, set[str]]] = {}
    for ev in ledger.all():
        if not is_anomaly_evidence(ev):
            continue

        for comp_clean, entry_ts in _extract_anomaly_entries(ev):
            comp_low = comp_clean.lower()
            connected = False
            if allowed_nodes:
                if comp_low in allowed_nodes:
                    connected = True
                elif graph is not None:
                    cands = graph.resolve(comp_clean)
                    if any(
                        c.node in allowed_nodes
                        for c in cands
                        if c.reason in ("exact", "last_segment")
                    ):
                        connected = True
            else:
                if comp_low in sig_text_tokens:
                    connected = True

            if not connected:
                continue

            prev_ts, prev_ids = by_comp.get(comp_low, (None, set()))
            new_ts = prev_ts
            if entry_ts is not None:
                new_ts = entry_ts if prev_ts is None else min(prev_ts, entry_ts)
            prev_ids.add(ev.id)
            by_comp[comp_low] = (new_ts, prev_ids)

    far_future = datetime(9999, 12, 31, tzinfo=timezone.utc)
    ranked = sorted(
        by_comp.items(),
        key=lambda kv: (kv[1][0] or far_future, kv[0]),
    )[:limit]
    return tuple(
        FirstFailureCandidate(
            component=comp,
            earliest_error_ts=ts,
            evidence_ids=tuple(sorted(eids)),
        )
        for comp, (ts, eids) in ranked
    )


def _signal_component_fallback(
    signals: Sequence[Signal],
    graph: DependencyGraph | None,
) -> str | None:
    for sig in signals:
        if graph is not None:
            for token in _COMP_TOKEN_RE.findall(f"{sig.source} {sig.summary}"):
                cands = graph.resolve(token)
                if len(cands) == 1 and cands[0].reason in ("exact", "last_segment"):
                    return cands[0].node
        if sig.source and sig.source not in ("alerts", "signal.json", "ticket.md", "signal.txt") and "/" not in sig.source:
            return sig.source
    return None


def _verify_component(
    component: str | None,
    signals: Sequence[Signal],
    ledger: EvidenceLedger,
    graph: DependencyGraph | None,
    candidates: tuple[FirstFailureCandidate, ...],
) -> tuple[bool, str | None]:
    if not component or component.lower() == "unknown":
        return False, None
    comp_low = component.lower()

    if candidates:
        cand_names = {c.component.lower() for c in candidates}
        if comp_low in cand_names:
            return True, None
        return (
            False,
            f"first_affected_component {component!r} is not among computed first-failure candidates {sorted(cand_names)}",
        )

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
        real_vs_false_reason=_truncate_word_boundary(reason, MAX_FREE_TEXT_LEN),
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
    return errs


def _cap_evidence_ids(
    raw_ids: Sequence[str],
    priority_ids: Sequence[str],
    limit: int = MAX_EVIDENCE_IDS,
) -> tuple[str, ...]:
    ordered: list[str] = []
    seen: set[str] = set()
    for eid in [*priority_ids, *raw_ids]:
        if eid not in seen:
            seen.add(eid)
            ordered.append(eid)
            if len(ordered) >= limit:
                break
    return tuple(ordered)


def _maintenance_false_alarm_evidence(ledger: EvidenceLedger) -> tuple[str, ...]:
    """Return supporting evidence IDs when all anomalies fit a declared maintenance window.

    Requires a structured maintenance window record, at least one anomaly
    timestamp inside the window, no anomaly timestamp outside every declared
    window, and recovery evidence for the window component. Uses structural
    semantics only (no incident IDs or error-message vocabulary).
    """
    flagged = {f.evidence_id for f in ledger.injection_flags()}
    evidence = [ev for ev in ledger.all() if ev.kind != "empty_result" and ev.id not in flagged]
    windows: list[tuple[str, datetime, datetime, set[str]]] = []
    for ev in evidence:
        comps = {c.lower() for c in component_names(ev)}
        for start, end in structured_maintenance_windows(ev):
            windows.append((ev.id, start, end, comps))
    if not windows:
        return ()

    anomaly_evidence = [ev for ev in evidence if is_anomaly_evidence(ev)]
    if not anomaly_evidence:
        return ()
    recovery_evidence = [ev for ev in evidence if is_recovery_evidence(ev)]
    if not recovery_evidence:
        return ()

    def _matches_component(ev, comps: set[str]) -> bool:
        if not comps:
            return False
        blob = (
            " ".join(component_names(ev))
            + " "
            + str(ev.metadata.get("reference", ""))
            + " "
            + ev.content
        ).lower()
        return any(comp and comp in blob for comp in comps)

    for window_id, start, end, comps in windows:
        if not comps:
            continue
        timed_anomalies = [
            ev for ev in anomaly_evidence
            if ev.timestamp is not None
            and start <= ev.timestamp.astimezone(timezone.utc) <= end
        ]
        if not timed_anomalies:
            continue
        if any(
            ev.timestamp is not None
            and not (start <= ev.timestamp.astimezone(timezone.utc) <= end)
            for ev in anomaly_evidence
        ):
            continue
        if not any(_matches_component(ev, comps) for ev in timed_anomalies):
            continue
        timed_recovery = [
            ev for ev in recovery_evidence
            if ev.timestamp is None
            or (start <= ev.timestamp.astimezone(timezone.utc) <= end)
        ]
        if not any(_matches_component(ev, comps) for ev in timed_recovery):
            continue
        support = [window_id]
        support.extend(ev.id for ev in timed_anomalies)
        support.extend(ev.id for ev in timed_recovery)
        return tuple(dict.fromkeys(support))
    return ()


def _finalize_result(
    parsed: BaseModel,
    *,
    signals: Sequence[Signal],
    ledger: EvidenceLedger,
    mask_session: MaskSession,
    graph: DependencyGraph | None,
    playbooks: dict[str, Playbook],
    grouping_cands: tuple[GroupingCandidate, ...],
    ff_cands: tuple[FirstFailureCandidate, ...],
) -> TriageResult:
    flagged_ids = {f.evidence_id for f in ledger.injection_flags()}
    ev_by_id = {ev.id: ev for ev in ledger.all()}
    notes: list[str] = []

    raw_domain: str = parsed.failure_domain  # type: ignore[attr-defined]
    other_label = _clean_model_text(parsed.other_label, mask_session)  # type: ignore[attr-defined]
    final_domain = f"other:{other_label}" if raw_domain == "other" and other_label else raw_domain
    runner_up = _clean_model_text(parsed.runner_up_domain, mask_session) or None  # type: ignore[attr-defined]

    # playbook_ids derived strictly by CODE from failure_domain / runner_up_domain.
    derived_playbooks = _derive_playbook_ids(final_domain, runner_up, playbooks)

    is_real: bool = parsed.is_real_incident  # type: ignore[attr-defined]
    raw_ev_ids = list(parsed.evidence_ids)  # type: ignore[attr-defined]
    raw_sev_ids = list(parsed.severity_evidence_ids)  # type: ignore[attr-defined]
    severity: str = parsed.severity  # type: ignore[attr-defined]
    sev_just = _clean_model_text(parsed.severity_justification, mask_session)  # type: ignore[attr-defined]
    real_reason = _clean_model_text(parsed.real_vs_false_reason, mask_session)  # type: ignore[attr-defined]
    group_reason = _clean_model_text(parsed.grouping_reason, mask_session)  # type: ignore[attr-defined]
    raw_comp = _clean_model_text(parsed.first_affected_component, mask_session) or None  # type: ignore[attr-defined]
    missing_info = [
        _clean_model_text(m, mask_session) for m in parsed.missing_information  # type: ignore[attr-defined]
    ]

    # Deterministic false-alarm guard: all observed anomalies fall inside a
    # declared structured maintenance window with recovery evidence for the
    # window component. The model cannot turn such a window into a real incident.
    maintenance_ids = _maintenance_false_alarm_evidence(ledger)
    if maintenance_ids and is_real:
        is_real = False
        final_domain = "none"
        runner_up = None
        derived_playbooks = _derive_playbook_ids(final_domain, runner_up, playbooks)
        severity = "none"
        sev_just = "not available in evidence (planned maintenance window with recovery)"
        real_reason = _truncate_word_boundary(
            "all observed anomalies fall within a declared maintenance window and recovery evidence is present",
            MAX_FREE_TEXT_LEN,
        )
        for eid in maintenance_ids:
            if eid not in raw_ev_ids:
                raw_ev_ids.append(eid)
        notes.append(
            "overridden: anomalies fit a declared maintenance window with recovery evidence"
        )

    # Merge any valid ledger E-### IDs written inside severity_justification.
    sev_id_set = list(dict.fromkeys(raw_sev_ids))
    for found_id in _EV_ID_RE.findall(sev_just):
        if found_id in ev_by_id and found_id not in sev_id_set:
            sev_id_set.append(found_id)

    # Cap evidence_ids at MAX_EVIDENCE_IDS (prioritizing severity + grouping IDs).
    grouping_ev_ids = [eid for g in grouping_cands for eid in g.evidence_ids]
    capped_ev_ids = _cap_evidence_ids(raw_ev_ids, [*sev_id_set, *grouping_ev_ids])

    # False-alarm verdict MUST cite at least one unflagged evidence ID.
    if not is_real:
        unflagged_cited = [eid for eid in capped_ev_ids if eid not in flagged_ids]
        if not unflagged_cited:
            is_real = True
            notes.append(
                "overridden: false-alarm verdict cited no unflagged evidence; kept as real incident"
            )

    # Severity checks: empty evidence OR relying only on flagged evidence -> unknown.
    if severity not in ("unknown", "none") and not sev_id_set:
        severity = "unknown"
        notes.append("overridden: severity had no supporting evidence IDs; replaced with unknown")
    elif sev_id_set and all(eid in flagged_ids for eid in sev_id_set):
        if severity != "unknown":
            notes.append(
                "overridden: severity relied only on flagged evidence; replaced with unknown"
            )
        severity = "unknown"
        sev_just = "not available in evidence (cited evidence was flagged for injection)"

    # SLA/SLO grounding check.
    if _SLA_TERM_RE.search(sev_just):
        source_blob = " ".join(
            [
                *(ev_by_id[eid].content for eid in [*capped_ev_ids, *sev_id_set] if eid in ev_by_id),
                *(sig.summary for sig in signals),
            ]
        )
        if not _SLA_TERM_RE.search(source_blob):
            notes.append("SLA/SLO statement not supported by cited evidence")
            if not any("sla" in m.lower() for m in missing_info):
                missing_info.append("SLA target")

    # Grouping set by CODE when supported; model may veto only via reject_grouping=True.
    reject_grp: bool = getattr(parsed, "reject_grouping", False)
    reject_grp_reason = _clean_model_text(
        getattr(parsed, "reject_grouping_reason", ""), mask_session
    )
    if grouping_cands and not reject_grp:
        top_grp = grouping_cands[0]
        final_grouped = top_grp.signal_ids
        group_reason = _truncate_word_boundary(
            f"shared upstream {list(top_grp.shared_upstream_nodes)} supported by {list(top_grp.evidence_ids)}",
            MAX_FREE_TEXT_LEN,
        )
    elif grouping_cands and reject_grp:
        final_grouped = ()
        notes.append(
            f"model vetoed code-computed grouping: {reject_grp_reason or 'no reason provided'}"
        )
    else:
        final_grouped = tuple(parsed.grouped_signal_ids)  # type: ignore[attr-defined]

    # A failure-domain label (e.g. "sql_or_transformation_error") is not a
    # component. Treat a model answer that just echoes final_domain as missing so
    # the deterministic evidence/signal fallback below can resolve a real one.
    if raw_comp and raw_comp.lower() == final_domain.lower():
        notes.append(
            f"model first_affected_component {raw_comp!r} duplicates failure_domain; resolving from evidence"
        )
        raw_comp = None
    comp_verified, comp_note = _verify_component(raw_comp, signals, ledger, graph, ff_cands)
    if comp_note:
        notes.append(comp_note)
    if not comp_verified and ff_cands and raw_comp and raw_comp.lower() not in {c.component.lower() for c in ff_cands}:
        best = ff_cands[0]
        raw_comp = best.component
        notes.append(f"model component unverified; using first-failure candidate {best.component}")
        comp_verified, comp_note2 = _verify_component(raw_comp, signals, ledger, graph, ff_cands)
        if comp_note2:
            notes.append(comp_note2)
    if not comp_verified:
        # Try to find a component from evidence (e.g. JSON records with
        # component/job_name fields) before falling back to signal heuristics.
        # Runs whenever the model-supplied component is unverified, even when it
        # was not "unknown", so a wrong model component is corrected from evidence.
        resolved_from_evidence = None
        for ev in ledger.all():
            if ev.kind == "empty_result":
                continue
            names = component_names(ev)
            if names:
                candidate = names[0]
                ok, _ = _verify_component(candidate, signals, ledger, graph, ff_cands)
                if ok:
                    resolved_from_evidence = candidate
                    notes.append(f"component from evidence: {candidate}")
                    break
        if resolved_from_evidence:
            raw_comp = resolved_from_evidence
            comp_verified = True
        else:
            sig_fallback = _signal_component_fallback(signals, graph)
            if sig_fallback:
                raw_comp = sig_fallback
                notes.append("symptom component; origin unverified")
            elif raw_comp is None or raw_comp.lower() == "unknown":
                raw_comp = "unknown"

    return TriageResult(
        is_real_incident=is_real,
        real_vs_false_reason=real_reason,
        failure_domain=final_domain,
        runner_up_domain=runner_up,
        severity=severity,  # type: ignore[arg-type]
        severity_justification=sev_just or "not available in evidence",
        first_affected_component=raw_comp,
        component_verified=comp_verified,
        grouped_signal_ids=final_grouped,
        grouping_reason=group_reason,
        playbook_ids=derived_playbooks,
        evidence_ids=capped_ev_ids,
        severity_evidence_ids=tuple(sev_id_set),
        missing_information=tuple(missing_info),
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

    grouping_cands = compute_grouping_candidates(
        signals, graph, ledger=ledger, window=grouping_window
    )
    ff_cands = compute_first_failure_candidates(signals, ledger, graph)
    catalog_text = _format_playbook_catalog(playbooks)

    extra_blocks: list[str] = []
    if grouping_cands:
        lines = [
            f"- Candidate group signals={list(g.signal_ids)} shared_upstream={list(g.shared_upstream_nodes)} evidence={list(g.evidence_ids)}"
            for g in grouping_cands
        ]
        extra_blocks.append(
            "## GROUPING CANDIDATES\n"
            + wrap_untrusted("GROUPING", "graph.shared_upstream", "\n".join(lines))
        )
    if ff_cands:
        lines = [
            f"- {c.component} (earliest_error={c.earliest_error_ts.isoformat() if c.earliest_error_ts else 'untimed'}, evidence={list(c.evidence_ids)})"
            for c in ff_cands
        ]
        extra_blocks.append(
            "## FIRST-FAILURE CANDIDATES\n"
            + wrap_untrusted("FIRST_FAILURE", "agent.triage", "\n".join(lines))
        )

    facts_suffix = ("\n\n" + "\n\n".join(extra_blocks)) if extra_blocks else ""
    user_content = f"## PLAYBOOKS\n{catalog_text}{facts_suffix}\n\n{context.prompt_body}"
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
        errs = _semantic_errors(parsed, valid_ev_ids, valid_sig_ids)
        if errs:
            retry_msg = (
                "Your previous response had validation errors (location: type): "
                + "; ".join(errs)
                + ". Return only valid JSON citing real IDs from the ledger."
            )
            parsed = _ask([*base_messages, ModelMessage(role="user", content=retry_msg)])
            errs2 = _semantic_errors(parsed, valid_ev_ids, valid_sig_ids)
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
        playbooks=playbooks,
        grouping_cands=grouping_cands,
        ff_cands=ff_cands,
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
