"""Deterministic claim and causal-link grounding verifier (Step 10a).

Checks evidence grounding (ID existence, verbatim quote match, quote
specificity, lexical token overlap, absence-claim rules, injection flags,
time-span ordering, and graph dependency path direction). This module checks
**grounding**, not logical entailment. No model calls and no file/network I/O.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Sequence

from pydantic import BaseModel, ConfigDict, Field

from adapters.semantics import (
    classify_status,
    identifier_variants,
    is_audit_evidence,
    is_change_evidence,
    is_change_related_evidence,
)
from agent.ledger import EvidenceLedger
from agent.schemas import (
    AlternativeHypothesisAssessment,
    CausalAssessment,
    CausalClassification,
    CausalLink,
    Claim,
    CorroborationSource,
    CounterfactualAssessment,
    Diagnosis,
    Evidence,
    Hypothesis,
)
from graph.dependency import DependencyGraph
from graph.timeline import ordering_caveats
from safety.injection_scan import has_injection_signal

MIN_QUOTE_CHARS = 12
MIN_QUOTE_WORDS = 3
MAX_QUOTE_EVIDENCE_HITS = 3

_WORD_RE = re.compile(r"[A-Za-z0-9_.:/-]+")
_IDENT_CHAR_RE = re.compile(r"[_.:/0-9-]")

_STOPWORDS = frozenset(
    {
        "about",
        "above",
        "after",
        "again",
        "against",
        "alert",
        "alerts",
        "because",
        "before",
        "being",
        "below",
        "between",
        "caused",
        "causes",
        "could",
        "during",
        "error",
        "errors",
        "event",
        "events",
        "evidence",
        "failed",
        "failure",
        "found",
        "having",
        "however",
        "incident",
        "issue",
        "likely",
        "logged",
        "other",
        "reported",
        "service",
        "should",
        "since",
        "state",
        "status",
        "still",
        "system",
        "their",
        "there",
        "these",
        "thing",
        "those",
        "through",
        "under",
        "until",
        "using",
        "where",
        "which",
        "while",
        "within",
        "without",
        "would",
    }
)


class ClaimCheck(BaseModel):
    """Per-claim deterministic grounding verification result."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    claim_id: str
    passed: bool
    is_absence_claim: bool = False
    reasons: tuple[str, ...] = ()
    shared_tokens: tuple[str, ...] = ()
    quote_hit_count: int = 0


class CausalLinkCheck(BaseModel):
    """Per-causal-link deterministic grounding verification result."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cause: str
    effect: str
    relation: str
    evidence_ids: tuple[str, ...] = ()
    verified: bool
    has_graph_path: bool | None = None
    ordering_status: str = "unknown"  # ok | risk | reversed | unknown
    reasons: tuple[str, ...] = ()


class VerificationReport(BaseModel):
    """Aggregate outcome of verifying a diagnosis against ledger and graph."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    verified_claims: tuple[Claim, ...] = ()
    removed_claims: tuple[Claim, ...] = ()
    claim_checks: tuple[ClaimCheck, ...] = ()
    causal_link_checks: tuple[CausalLinkCheck, ...] = ()
    verified_causal_links: tuple[CausalLink, ...] = ()
    unverified_causal_links: tuple[CausalLink, ...] = ()
    absence_claim_ids: tuple[str, ...] = ()
    ordering_risks: tuple[str, ...] = ()
    root_chain_ordering_risks: tuple[str, ...] = ()
    cause_before_effect: bool | None = None
    symptom_equals_root_cause: bool = False
    root_cause_verified: bool = False
    effective_root_cause: str | None = None
    causal_assessment: CausalAssessment | None = None
    notes: tuple[str, ...] = ()


def _normalize_ws(text: str) -> str:
    return " ".join(text.split()).lower()


def _parse_iso_utc(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    norm = raw.strip()
    if norm.endswith("Z"):
        norm = norm[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _evidence_span(ev: Evidence) -> tuple[datetime, datetime] | None:
    start = _parse_iso_utc(ev.metadata.get("first_timestamp")) or ev.timestamp
    end = _parse_iso_utc(ev.metadata.get("last_timestamp")) or start
    if start is None:
        return None
    if end is None or end < start:
        end = start
    return start, end


def _combined_span(items: Sequence[Evidence]) -> tuple[datetime, datetime] | None:
    spans = [sp for ev in items if (sp := _evidence_span(ev)) is not None]
    if not spans:
        return None
    return min(s[0] for s in spans), max(s[1] for s in spans)


def distinctive_tokens(text: str) -> set[str]:
    """Extract identifier-like tokens or >=5-letter non-stopword tokens."""
    out: set[str] = set()
    for raw in _WORD_RE.findall(text):
        tok = raw.strip(".,:;!?()[]{}\"'`").lower()
        if len(tok) < 3:
            continue
        if _IDENT_CHAR_RE.search(tok):
            out.add(tok)
        elif tok.isalpha() and len(tok) >= 5 and tok not in _STOPWORDS:
            out.add(tok)
    return out


def _quote_has_enough_words(quote: str, word_count: int) -> bool:
    if word_count >= MIN_QUOTE_WORDS:
        return True
    # Structured data lines (CSV headers, JSON/YAML key-value pairs, diffs)
    # can be highly specific with fewer whitespace-separated words.
    if word_count >= 1 and len(quote) >= MIN_QUOTE_CHARS:
        return any(ch in quote for ch in (",", ":", "=", "{", "}", "[", "]"))
    return False


def _component_aliases(component: str, graph: DependencyGraph) -> set[str]:
    base = component.strip().lower()
    aliases: set[str] = set()
    aliases.update(identifier_variants(base))
    aliases.update(c.node for c in graph.resolve(component))
    for val in list(aliases):
        aliases.update(identifier_variants(val))
    return {a for a in aliases if len(a) >= 3}


def _evidence_matches_component(
    ev: Evidence,
    component: str,
    graph: DependencyGraph,
) -> bool:
    comp_low = component.strip().lower()
    if not comp_low:
        return False
    aliases = _component_aliases(component, graph)
    aliases.add(comp_low)

    for key in ("component", "job", "table", "service", "task", "resource"):
        val = ev.metadata.get(key)
        if isinstance(val, str) and val.strip():
            val_low = val.strip().lower()
            if val_low == comp_low or val_low in aliases:
                return True
            if any(alias in val_low or val_low in alias for alias in aliases):
                return True
            if any(c.node in aliases for c in graph.resolve(val)):
                return True

    ref = str(ev.metadata.get("reference", "")).lower()
    if ref and any(alias in ref for alias in aliases):
        return True
    if ev.kind == "git_commit":
        # Match changed paths, not arbitrary SQL/commit-body words.
        for line in ev.content.splitlines():
            if line.startswith(("diff --git ", "+++ b/", "--- a/")):
                low = line.lower()
                if any(alias in low for alias in aliases):
                    return True
    # Error/log lines frequently name their emitting component in the body itself.
    body_low = ev.content.lower()
    if any(alias in body_low for alias in aliases if len(alias) >= 3):
        return True
    return False


def _is_corroborating_change_or_audit(ev: Evidence) -> bool:
    """Change/config/audit records are relevant context for an in-window cause."""
    return is_change_related_evidence(ev) or is_audit_evidence(ev)


def _has_mixed_tz_uncertainty(evidence: Sequence[Evidence]) -> bool:
    has_assumed = False
    has_explicit = False
    for ev in evidence:
        if ev.metadata.get("timezone_assumed"):
            has_assumed = True
        elif ev.timestamp is not None:
            has_explicit = True
    return has_assumed and has_explicit


def _resolve_single_node(graph: DependencyGraph, name: str) -> str | None:
    cands = graph.resolve(name)
    exact = [c.node for c in cands if c.reason == "exact"]
    if len(exact) == 1:
        return exact[0]
    if len(cands) == 1:
        return cands[0].node
    return None


def _is_change_claim(claim: Claim, by_id: dict[str, Evidence]) -> bool:
    """Classify a change claim structurally (evidence kind/metadata), not by prose."""
    if claim.statement.startswith("Commit "):
        return True
    ev = by_id.get(claim.evidence_ids[0]) if claim.evidence_ids else None
    if ev is None:
        return False
    return is_change_evidence(ev) or is_audit_evidence(ev)


def _claim_evidence_kinds(
    claim: Claim, by_id: dict[str, Evidence]
) -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    for eid in claim.evidence_ids:
        ev = by_id.get(eid)
        if ev is not None and ev.kind != "empty_result":
            out.add((ev.kind, ev.source))
    return out


def _evidence_is_baseline(ev: Evidence) -> bool:
    return any(
        classify_status(str(ev.metadata.get(key) or "")) == "success"
        for key in ("status", "state", "outcome")
        if ev.metadata.get(key) is not None
    )


def _ordering_status(
    cause_before_effect: bool | None,
    ordering_risks: Sequence[str],
    root_chain_ordering_risks: Sequence[str],
) -> str:
    combined = " ".join([*ordering_risks, *root_chain_ordering_risks]).lower()
    if cause_before_effect is False or any(
        term in combined for term in ("reversed", "later than", "after effect")
    ):
        return "reversed"
    if root_chain_ordering_risks:
        return "risk"
    if "overlap" in combined or "uncertain" in combined:
        return "risk"
    if cause_before_effect is True:
        return "ok"
    return "unknown"


def _classified_alternatives(
    hypotheses: Sequence[Hypothesis],
    *,
    supported_hypothesis_id: str | None,
    primary_classification: CausalClassification,
    by_id: dict[str, Evidence],
) -> list[AlternativeHypothesisAssessment]:
    alternatives: list[AlternativeHypothesisAssessment] = []
    for hyp in hypotheses:
        if hyp.status == "rejected" and hyp.refuting_evidence_ids:
            classification: CausalClassification = "REJECTED_HYPOTHESIS"
            evidence_ids = list(hyp.refuting_evidence_ids)
            rationale = "hypothesis refuted by cited evidence"
        elif hyp.id == supported_hypothesis_id and hyp.status == "supported":
            classification = primary_classification
            evidence_ids = list(hyp.supporting_evidence_ids)
            rationale = "primary supported hypothesis matches the causal assessment"
        elif hyp.status == "supported" and hyp.supporting_evidence_ids:
            # A second supported hypothesis is not confirmed by this assessment;
            # it remains a competing probable factor unless the primary is absent.
            classification = (
                "PROBABLE_CAUSE"
                if primary_classification == "CONFIRMED_CAUSE"
                else "CONTRIBUTING_FACTOR"
            )
            evidence_ids = list(hyp.supporting_evidence_ids)
            rationale = "competing supported hypothesis not confirmed as primary cause"
        else:
            classification = "INSUFFICIENT_EVIDENCE"
            evidence_ids = list(hyp.supporting_evidence_ids or hyp.refuting_evidence_ids)
            rationale = "hypothesis remains open or lacks decisive evidence"
        # Filter to evidence actually present so assessments never cite unknown IDs.
        valid_ids = [eid for eid in evidence_ids if eid in by_id]
        alternatives.append(
            AlternativeHypothesisAssessment(
                hypothesis_id=hyp.id,
                statement=hyp.statement,
                classification=classification,
                evidence_ids=valid_ids,
                rationale=rationale,
            )
        )
    return alternatives


def assess_causality(
    diagnosis: Diagnosis,
    ledger: EvidenceLedger,
    graph: DependencyGraph,
    *,
    verified_claims: Sequence[Claim],
    verified_causal_links: Sequence[CausalLink] = (),
    unverified_causal_links: Sequence[CausalLink] = (),
    hypotheses: Sequence[Hypothesis] = (),
    supported_hypothesis_id: str | None = None,
    ordering_risks: Sequence[str] = (),
    root_chain_ordering_risks: Sequence[str] = (),
    cause_before_effect: bool | None = None,
    symptom_equals_root_cause: bool = False,
    cause_component: str | None = None,
    symptom_evidence_ids: Sequence[str] = (),
    root_cause_claim_ids: Sequence[str] | None = None,
    root_cause_present: bool | None = None,
) -> CausalAssessment:
    """Compute the deterministic Pass 3 causal classification.

    This is a reasoning-support assessment, not an execution engine: it never
    calls a model and never mutates evidence. ``CONFIRMED_CAUSE`` is the only
    classification eligible for a remediation proposal.
    """
    all_ev = ledger.all()
    by_id = {ev.id: ev for ev in all_ev}
    flagged_ids = {f.evidence_id for f in ledger.injection_flags()}
    ordered_verified = list(verified_claims)

    non_absence = [
        c
        for c in ordered_verified
        if c.evidence_ids
        and not all(
            by_id.get(eid) is not None and by_id[eid].kind == "empty_result"
            for eid in c.evidence_ids
        )
    ]
    rc_scope = (
        set(root_cause_claim_ids)
        if root_cause_claim_ids is not None
        else {c.id for c in non_absence}
    )
    rc_claims = [c for c in non_absence if c.id in rc_scope]

    def _claim_uses_only_clean_evidence(c: Claim) -> bool:
        # Verified claims already passed the verifier; this is a final defensive
        # check that a flagged evidence ID is never counted as causal support.
        return not any(eid in flagged_ids for eid in c.evidence_ids)

    clean_rc_claims = [c for c in rc_claims if _claim_uses_only_clean_evidence(c)]
    change_claims = [c for c in clean_rc_claims if _is_change_claim(c, by_id)]
    non_change_claims = [c for c in clean_rc_claims if c not in change_claims]

    corroboration_map: dict[tuple[str, str], list[str]] = {}
    for c in clean_rc_claims:
        for eid in c.evidence_ids:
            ev = by_id.get(eid)
            if ev is None or ev.kind == "empty_result":
                continue
            corroboration_map.setdefault((ev.kind, ev.source), []).append(eid)
    corroboration = [
        CorroborationSource(
            kind=kind,
            source=source,
            evidence_ids=list(dict.fromkeys(eids)),
        )
        for (kind, source), eids in sorted(corroboration_map.items())
    ]
    distinct_kinds = {item.kind for item in corroboration}
    distinct_sources = {item.source for item in corroboration}
    has_independent_corroboration = (
        len(distinct_kinds) >= 2 or len(distinct_sources) >= 2
    )

    ordering_status = _ordering_status(
        cause_before_effect, ordering_risks, root_chain_ordering_risks
    )
    rc_present = (
        bool(diagnosis.root_cause and diagnosis.root_cause.strip())
        if root_cause_present is None
        else root_cause_present
    )
    if symptom_equals_root_cause:
        rc_present = False

    # Counterfactual / baseline check: only mark SUPPORTED when a healthy or
    # successful baseline evidence item exists (structured metadata or adapter
    # status field). Temporal precedence alone is not a formal counterfactual.
    baseline_ev = [ev for ev in all_ev if _evidence_is_baseline(ev)]
    baseline_ids = [ev.id for ev in baseline_ev]
    baseline_claim_ids = [
        c.id
        for c in clean_rc_claims
        if any(eid in set(baseline_ids) for eid in c.evidence_ids)
    ]
    outcome_exists = bool(symptom_evidence_ids) or bool(non_change_claims)
    if ordering_status == "reversed" or cause_before_effect is False:
        counterfactual = CounterfactualAssessment(
            status="CONTRADICTED",
            basis_claim_ids=[c.id for c in clean_rc_claims],
            basis_evidence_ids=list(dict.fromkeys(baseline_ids)),
            rationale="cause evidence is ordered after the observed effect",
        )
    elif baseline_ids and outcome_exists:
        counterfactual = CounterfactualAssessment(
            status="SUPPORTED",
            basis_claim_ids=baseline_claim_ids,
            basis_evidence_ids=list(dict.fromkeys(baseline_ids)),
            rationale=(
                "a healthy/successful baseline evidence item is present alongside the "
                "verified cause and observed outcome"
            ),
        )
    else:
        counterfactual = CounterfactualAssessment(
            status="NOT_TESTABLE",
            basis_claim_ids=baseline_claim_ids,
            basis_evidence_ids=list(dict.fromkeys(baseline_ids)),
            rationale=(
                "no healthy/successful baseline or control evidence is present; "
                "causal assessment relies on grounded change/effect evidence only"
            ),
        )

    # Determine classification.
    has_rejected_all = bool(hypotheses) and all(h.status == "rejected" for h in hypotheses)
    classification: CausalClassification
    rationale: str
    if has_rejected_all and not clean_rc_claims:
        classification = "REJECTED_HYPOTHESIS"
        rationale = "all candidate hypotheses were rejected by cited evidence"
    elif not rc_present or not clean_rc_claims:
        classification = "INSUFFICIENT_EVIDENCE"
        rationale = (
            "no verified non-absence root-cause claim supports the diagnosis"
            if rc_present or not clean_rc_claims
            else "no root-cause statement was verified"
        )
    elif (
        change_claims
        and outcome_exists
        and has_independent_corroboration
        and ordering_status != "reversed"
        and not root_chain_ordering_risks
        and counterfactual.status != "CONTRADICTED"
    ):
        classification = "CONFIRMED_CAUSE"
        rationale = (
            "verified root-cause and change claims are independently corroborated "
            f"({len(distinct_kinds)} evidence kind(s), {len(distinct_sources)} source(s)) "
            f"with ordering status '{ordering_status}'"
        )
    elif change_claims and (
        ordering_status == "reversed" or counterfactual.status == "CONTRADICTED"
    ):
        classification = "INSUFFICIENT_EVIDENCE"
        rationale = (
            "cause evidence is ordered after the observed effect; temporal "
            "precedence contradicts the causal claim"
        )
    elif change_claims:
        classification = "PROBABLE_CAUSE"
        missing_dims: list[str] = []
        if not has_independent_corroboration:
            missing_dims.append("independent corroboration")
        if not outcome_exists:
            missing_dims.append("verified observed outcome claim")
        if ordering_status in ("risk", "unknown") or root_chain_ordering_risks:
            missing_dims.append("unambiguous cause-before-effect ordering")
        rationale = (
            "verified cause claims exist but confirmation is missing: "
            + (", ".join(missing_dims) or "one or more verification dimensions")
        )
    elif clean_rc_claims:
        classification = "CONTRIBUTING_FACTOR"
        rationale = (
            "verified claims support a contributing factor but do not include a "
            "structural change/cause claim sufficient to establish primary cause"
        )
    else:
        classification = "INSUFFICIENT_EVIDENCE"
        rationale = "no causal evidence survived deterministic verification"

    alternatives = _classified_alternatives(
        hypotheses,
        supported_hypothesis_id=supported_hypothesis_id,
        primary_classification=classification,
        by_id=by_id,
    )

    return CausalAssessment(
        classification=classification,
        rationale=rationale,
        root_cause_claim_ids=[c.id for c in clean_rc_claims],
        corroboration=corroboration,
        counterfactual=counterfactual,
        alternative_hypotheses=alternatives,
        ordering_status=ordering_status,  # type: ignore[arg-type]
        eligible_for_remediation=classification == "CONFIRMED_CAUSE",
    )


def verify_claims(
    diagnosis: Diagnosis,
    ledger: EvidenceLedger,
    graph: DependencyGraph,
    *,
    hypotheses: Sequence[Hypothesis] = (),
    causal_links: Sequence[CausalLink] = (),
    supported_hypothesis_id: str | None = None,
    cause_component: str | None = None,
    symptom_evidence_ids: Sequence[str] = (),
    root_cause_claim_ids: Sequence[str] | None = None,
) -> VerificationReport:
    """Verify diagnosis claims and causal links deterministically.

    Failing claims are REMOVED, never repaired. If ``diagnosis.root_cause`` is
    set and no verified supporting claim remains (or symptom equals root cause),
    ``effective_root_cause`` becomes ``None``.
    """
    all_ev = ledger.all()
    by_id = {ev.id: ev for ev in all_ev}
    flagged_ids = {f.evidence_id for f in ledger.injection_flags()}
    caveats = ordering_caveats(all_ev)
    tz_uncertain = _has_mixed_tz_uncertainty(all_ev)

    supported_ev_ids: set[str] = set()
    if supported_hypothesis_id:
        for hyp in hypotheses:
            if hyp.id == supported_hypothesis_id:
                supported_ev_ids.update(hyp.supporting_evidence_ids)
                break
    else:
        for hyp in hypotheses:
            if hyp.status == "supported":
                supported_ev_ids.update(hyp.supporting_evidence_ids)

    enforce_rc_scope = bool(
        diagnosis.root_cause is not None and (supported_ev_ids or cause_component)
    )
    rc_claim_id_set = (
        set(root_cause_claim_ids)
        if root_cause_claim_ids is not None
        else {c.id for c in diagnosis.claims}
    )

    verified_claims: list[Claim] = []
    removed_claims: list[Claim] = []
    claim_checks: list[ClaimCheck] = []
    absence_claim_ids: list[str] = []
    notes: list[str] = []
    ordering_risks: list[str] = []
    root_chain_risks: list[str] = []

    for caveat in caveats:
        if "reduced by manifest hint" in caveat.lower():
            # An explicit bundle-level timezone declaration resolves un-zoned
            # records under that zone; the caveat remains visible in timeline
            # output but does not manufacture ordering uncertainty.
            continue
        if "mixed" in caveat.lower() or "overlapping" in caveat.lower():
            ordering_risks.append(caveat)

    for claim in diagnosis.claims:
        reasons: list[str] = []
        missing_ids = [eid for eid in claim.evidence_ids if eid not in by_id]
        if missing_ids:
            reasons.append(f"unknown evidence IDs: {', '.join(missing_ids)}")

        cited_ev = [by_id[eid] for eid in claim.evidence_ids if eid in by_id]
        flagged_cited = [eid for eid in claim.evidence_ids if eid in flagged_ids]
        if flagged_cited:
            # Line-level decontamination: a chunk flagged for one injected line may
            # still ground a claim whose verbatim quote contains no directive text.
            quote_is_clean = bool(claim.quote) and not has_injection_signal(claim.quote or "")
            if not quote_is_clean:
                reasons.append(
                    f"cites injection-flagged evidence: {', '.join(flagged_cited)}"
                )

        is_absence = bool(cited_ev) and all(ev.kind == "empty_result" for ev in cited_ev)
        quote_hits = 0
        shared_toks: list[str] = []

        if is_absence:
            # Addendum #3: absence claims citing empty_result allowed without a quote.
            if claim.quote and claim.quote.strip():
                if not any(ledger.contains_quote(ev.id, claim.quote) for ev in cited_ev):
                    reasons.append("quote does not match cited empty_result evidence")
        else:
            quote = (claim.quote or "").strip()
            if not quote:
                reasons.append("non-absence claim requires a verbatim quote")
            else:
                if len(quote) < MIN_QUOTE_CHARS:
                    reasons.append(
                        f"quote too short ({len(quote)} chars < {MIN_QUOTE_CHARS})"
                    )
                word_count = len(quote.split())
                if not _quote_has_enough_words(quote, word_count):
                    reasons.append(
                        f"quote has too few words ({word_count} < {MIN_QUOTE_WORDS})"
                    )

                matched_cited = [
                    ev.id for ev in cited_ev if ledger.contains_quote(ev.id, quote)
                ]
                if not matched_cited:
                    reasons.append("verbatim quote not found in any cited evidence")
                else:
                    quote_hits = len({
                        " ".join(ev.content.split()).lower()
                        for ev in all_ev
                        if ledger.contains_quote(ev.id, quote)
                    })
                    if quote_hits > MAX_QUOTE_EVIDENCE_HITS:
                        reasons.append(
                            f"quote not specific enough (appears in {quote_hits} evidence items > {MAX_QUOTE_EVIDENCE_HITS})"
                        )

                claim_toks = distinctive_tokens(claim.statement)
                quote_toks = distinctive_tokens(quote)
                overlap = sorted(claim_toks & quote_toks)
                shared_toks = overlap
                if not overlap:
                    reasons.append(
                        "claim and quote share no distinctive token (lexical floor)"
                    )

        # Addendum #4: root-cause claims must cite evidence from supported hypothesis
        # or cause component.
        if enforce_rc_scope and claim.id in rc_claim_id_set and not is_absence:
            in_hyp = any(eid in supported_ev_ids for eid in claim.evidence_ids)
            in_comp = bool(
                cause_component
                and any(
                    _evidence_matches_component(ev, cause_component, graph)
                    for ev in cited_ev
                )
            )
            in_symptom = any(eid in set(symptom_evidence_ids) for eid in claim.evidence_ids)
            in_related_change = any(
                _is_corroborating_change_or_audit(ev) for ev in cited_ev
            )
            # A decontaminated observation quoting only clean text from injection-
            # flagged evidence is a legitimate factual observation, not an
            # unsupported root-cause assertion; do not scope-remove it.
            flagged_cited_clean = bool(flagged_cited) and bool(claim.quote) and not has_injection_signal(
                claim.quote or ""
            )
            if not (in_hyp or in_comp or in_symptom or in_related_change or flagged_cited_clean):
                reasons.append(
                    "root-cause claim does not cite evidence from supported hypothesis or cause component"
                )

        passed = len(reasons) == 0
        if passed:
            verified_claims.append(claim)
            if is_absence:
                absence_claim_ids.append(claim.id)
        else:
            removed_claims.append(claim)

        claim_checks.append(
            ClaimCheck(
                claim_id=claim.id,
                passed=passed,
                is_absence_claim=is_absence,
                reasons=tuple(reasons),
                shared_tokens=tuple(shared_toks),
                quote_hit_count=quote_hits,
            )
        )

    # Check symptom vs root cause wording.
    symptom_eq_rc = False
    if diagnosis.root_cause is not None:
        if _normalize_ws(diagnosis.symptom) == _normalize_ws(diagnosis.root_cause):
            symptom_eq_rc = True
            notes.append("symptom statement matches root_cause statement; root_cause cleared")

    # Check cause vs symptom time-span ordering (Addendum #5).
    cause_before_effect: bool | None = None
    if verified_claims and symptom_evidence_ids:
        sym_id_set = set(symptom_evidence_ids)
        # Prefer structural change/audit claims as the cause side of the
        # cause-vs-effect ordering check. Corroborating alert or outcome records
        # (e.g. a signal emitted after the failure) must not widen the cause span
        # and manufacture an artificial overlap with the symptom span.
        change_cause_claims = [
            c for c in verified_claims if _is_change_claim(c, by_id)
        ]
        cause_claims = change_cause_claims or list(verified_claims)
        cause_ev = [
            by_id[eid]
            for c in cause_claims
            for eid in c.evidence_ids
            if eid in by_id and eid not in sym_id_set
        ]
        if not cause_ev:
            cause_ev = [
                by_id[eid]
                for c in cause_claims
                for eid in c.evidence_ids
                if eid in by_id
            ]
        sym_ev = [by_id[eid] for eid in symptom_evidence_ids if eid in by_id]
        cause_span = _combined_span(cause_ev)
        sym_span = _combined_span(sym_ev)
        if cause_span is not None and sym_span is not None:
            c_start, c_end = cause_span
            s_start, s_end = sym_span
            if c_end < s_start:
                cause_before_effect = True
            elif c_start > s_end:
                cause_before_effect = False
                if tz_uncertain:
                    msg = "cause evidence appears after symptom evidence under uncertain timezone basis"
                else:
                    msg = "cause evidence timestamp is later than symptom evidence timestamp"
                ordering_risks.append(msg)
                root_chain_risks.append(msg)
            else:
                # Overlapping spans are an ordering risk, never proof of order.
                cause_before_effect = None
                msg = "cause and symptom evidence time spans overlap; ordering is unresolved"
                ordering_risks.append(msg)
                root_chain_risks.append(msg)

    # Verify causal links (graph path direction + evidence validity + ordering).
    link_checks: list[CausalLinkCheck] = []
    verified_links: list[CausalLink] = []
    unverified_links: list[CausalLink] = []

    for link in causal_links:
        l_reasons: list[str] = []
        missing_l = [eid for eid in link.evidence_ids if eid not in by_id]
        if missing_l:
            l_reasons.append(f"unknown evidence IDs: {', '.join(missing_l)}")
        flagged_l = [eid for eid in link.evidence_ids if eid in flagged_ids]
        if flagged_l:
            l_reasons.append(
                f"cites injection-flagged evidence: {', '.join(flagged_l)}"
            )

        has_graph_path: bool | None = None
        src_node = _resolve_single_node(graph, link.cause)
        dst_node = _resolve_single_node(graph, link.effect)
        if src_node is not None and dst_node is not None and src_node != dst_node:
            p = graph.path(src_node, dst_node)
            has_graph_path = bool(p)
            if not has_graph_path:
                l_reasons.append(
                    f"no dependency path in evidence from {src_node} to {dst_node}"
                )

        ordering_status = "unknown"
        if cause_component and src_node is not None and dst_node is not None:
            l_ev = [by_id[eid] for eid in link.evidence_ids if eid in by_id]
            src_ev = [e for e in l_ev if _evidence_matches_component(e, link.cause, graph)]
            dst_ev = [e for e in l_ev if _evidence_matches_component(e, link.effect, graph)]
            sp_src = _combined_span(src_ev)
            sp_dst = _combined_span(dst_ev)
            if sp_src is not None and sp_dst is not None:
                if sp_src[1] < sp_dst[0]:
                    ordering_status = "ok"
                elif sp_src[0] > sp_dst[1]:
                    if tz_uncertain:
                        ordering_status = "risk"
                        msg = f"causal link {link.cause}->{link.effect} reversed under uncertain timezone basis"
                        ordering_risks.append(msg)
                        root_chain_risks.append(msg)
                    else:
                        ordering_status = "reversed"
                        l_reasons.append(
                            f"cause {link.cause} time span is after effect {link.effect}"
                        )
                else:
                    ordering_status = "risk"
                    msg = f"causal link {link.cause}->{link.effect} has overlapping evidence time spans"
                    ordering_risks.append(msg)
                    root_chain_risks.append(msg)

        is_ok = len(l_reasons) == 0
        if is_ok:
            verified_links.append(link)
        else:
            unverified_links.append(link)
        link_checks.append(
            CausalLinkCheck(
                cause=link.cause,
                effect=link.effect,
                relation=link.relation,
                evidence_ids=tuple(link.evidence_ids),
                verified=is_ok,
                has_graph_path=has_graph_path,
                ordering_status=ordering_status,
                reasons=tuple(l_reasons),
            )
        )

    # Mark mixed-timezone caveats as root-chain risks only when cited root-chain
    # evidence itself carries an assumed timezone.
    cited_root_ids = {
        eid
        for c in verified_claims
        for eid in c.evidence_ids
        if eid in by_id
    } | {
        eid
        for l in verified_links
        for eid in l.evidence_ids
        if eid in by_id
    }
    if tz_uncertain and any(by_id[eid].metadata.get("timezone_assumed") for eid in cited_root_ids):
        for caveat in caveats:
            if "mixed" in caveat.lower() and "reduced by manifest hint" not in caveat.lower():
                root_chain_risks.append(caveat)

    # Deduplicate ordering risks deterministically while preserving order.
    dedup_risks = tuple(dict.fromkeys(ordering_risks))
    dedup_root_risks = tuple(dict.fromkeys(root_chain_risks))

    has_verified_support = bool(
        [c for c in verified_claims if c.id in rc_claim_id_set]
        if enforce_rc_scope
        else verified_claims
    )
    if diagnosis.root_cause is not None and not symptom_eq_rc and has_verified_support:
        effective_rc = diagnosis.root_cause
        rc_verified = True
    else:
        effective_rc = None
        rc_verified = False
        if diagnosis.root_cause is not None and not symptom_eq_rc and not has_verified_support:
            notes.append("no verified supporting claim for root_cause; root_cause cleared")

    assessment = assess_causality(
        diagnosis,
        ledger,
        graph,
        verified_claims=tuple(verified_claims),
        verified_causal_links=tuple(verified_links),
        unverified_causal_links=tuple(unverified_links),
        hypotheses=hypotheses,
        supported_hypothesis_id=supported_hypothesis_id,
        ordering_risks=dedup_risks,
        root_chain_ordering_risks=dedup_root_risks,
        cause_before_effect=cause_before_effect,
        symptom_equals_root_cause=symptom_eq_rc,
        cause_component=cause_component,
        symptom_evidence_ids=symptom_evidence_ids,
        root_cause_claim_ids=rc_claim_id_set if enforce_rc_scope else None,
        root_cause_present=bool(effective_rc),
    )

    return VerificationReport(
        verified_claims=tuple(verified_claims),
        removed_claims=tuple(removed_claims),
        claim_checks=tuple(claim_checks),
        causal_link_checks=tuple(link_checks),
        verified_causal_links=tuple(verified_links),
        unverified_causal_links=tuple(unverified_links),
        absence_claim_ids=tuple(absence_claim_ids),
        ordering_risks=dedup_risks,
        root_chain_ordering_risks=dedup_root_risks,
        cause_before_effect=cause_before_effect,
        symptom_equals_root_cause=symptom_eq_rc,
        root_cause_verified=rc_verified,
        effective_root_cause=effective_rc,
        causal_assessment=assessment,
        notes=tuple(notes),
    )
