"""Append-only evidence ledger with whole-result masking before chunking."""

from __future__ import annotations

from datetime import datetime, timezone

from adapters import AdapterRegistry, default_registry
from agent.schemas import Evidence, InjectionFlag
from broker.sources import Clock, RetrievalResult, default_utc_clock
from safety.masker import MaskSession, mask_text
from safety.pipeline import sanitize_evidence

_MAX_EMPTY_DESC_LEN = 300


def _normalize_ws(text: str) -> str:
    return " ".join(text.split())


class EvidenceLedger:
    """Append-only ledger storing masked (non-neutralized) ``Evidence`` entries."""

    def __init__(
        self,
        mask_session: MaskSession,
        *,
        clock: Clock | None = None,
        registry: AdapterRegistry | None = None,
        default_timezone: str | None = None,
    ) -> None:
        self._mask_session = mask_session
        self._clock: Clock = clock or default_utc_clock
        self._default_timezone = default_timezone
        self._custom_registry = registry is not None
        self._registry = registry or default_registry(default_timezone=default_timezone)
        self._entries: list[Evidence] = []
        self._by_id: dict[str, Evidence] = {}
        self._dedup: dict[tuple[str, str, str, str], Evidence] = {}
        self._flags: list[InjectionFlag] = []
        self._masked_count = 0

    def _now(self) -> datetime:
        ts = self._clock()
        if ts.tzinfo is None or ts.utcoffset() is None:
            raise ValueError("clock must return a timezone-aware datetime")
        return ts.astimezone(timezone.utc)

    def _next_id(self) -> str:
        return f"E-{len(self._entries) + 1:03d}"

    def _store_entry(
        self,
        entry: Evidence,
        flags: list[InjectionFlag],
        *,
        effective_tz: str = "",
    ) -> Evidence:
        frozen_copy = Evidence.model_validate(entry.model_dump())
        self._entries.append(frozen_copy)
        self._by_id[frozen_copy.id] = frozen_copy
        dedup_key = (
            frozen_copy.source,
            str(frozen_copy.metadata.get("reference", "")),
            frozen_copy.content,
            effective_tz,
        )
        self._dedup[dedup_key] = frozen_copy
        self._flags.extend(flags)
        return Evidence.model_validate(frozen_copy.model_dump())

    def ingest(
        self,
        result: RetrievalResult,
        *,
        default_timezone: str | None = None,
        extra_metadata: dict[str, object] | None = None,
    ) -> list[Evidence]:
        """Mask the whole result first, then adapt, sanitize metadata, and store."""
        effective_tz = (
            default_timezone if default_timezone is not None else self._default_timezone
        )
        tz_key = effective_tz or ""
        if default_timezone is not None and default_timezone != self._default_timezone:
            registry = default_registry(default_timezone=default_timezone)
        else:
            registry = self._registry

        masked_content, c_count = mask_text(result.content, self._mask_session)
        masked_ref, r_count = mask_text(result.reference, self._mask_session)
        self._masked_count += c_count + r_count

        masked_result = RetrievalResult.model_validate(
            {
                **result.model_dump(),
                "content": masked_content,
                "reference": masked_ref,
            }
        )

        drafts = registry.parse(masked_result)
        stored: list[Evidence] = []
        for draft in drafts:
            dedup_key = (draft.source, draft.reference, draft.content, tz_key)
            existing = self._dedup.get(dedup_key)
            if existing is not None:
                stored.append(Evidence.model_validate(existing.model_dump()))
                continue

            ev_id = self._next_id()
            meta = dict(draft.metadata)
            if extra_metadata and extra_metadata.get("truncated_file"):
                # A truncated prefix chunk's earliest line must not pose as the
                # file's first-failure time; deferred search results carry real times.
                meta.pop("first_timestamp", None)
                meta.pop("last_timestamp", None)
            if extra_metadata:
                meta.update(extra_metadata)
            meta["reference"] = draft.reference
            provisional = Evidence(
                id=ev_id,
                source=draft.source,
                kind=draft.kind,
                content=draft.content,
                timestamp=None if (extra_metadata and extra_metadata.get("truncated_file")) else draft.timestamp,
                metadata=meta,
            )
            sanitized, flags, s_count = sanitize_evidence(provisional, self._mask_session)
            self._masked_count += s_count
            stored.append(self._store_entry(sanitized, flags, effective_tz=tz_key))
        return stored

    def record_empty_result(
        self,
        source: str,
        reference: str,
        description: str,
    ) -> Evidence:
        """Record a citable ``empty_result`` entry with masked, capped description."""
        masked_desc, d_count = mask_text(description, self._mask_session)
        masked_ref, r_count = mask_text(reference, self._mask_session)
        self._masked_count += d_count + r_count
        capped_desc = masked_desc[:_MAX_EMPTY_DESC_LEN]

        dedup_key = (source, masked_ref, capped_desc, "")
        existing = self._dedup.get(dedup_key)
        if existing is not None:
            return Evidence.model_validate(existing.model_dump())

        entry = Evidence(
            id=self._next_id(),
            source=source,
            kind="empty_result",
            content=capped_desc,
            timestamp=self._now(),
            metadata={"reference": masked_ref},
        )
        return self._store_entry(entry, [], effective_tz="")

    def get(self, evidence_id: str) -> Evidence | None:
        """Return a defensive copy of an entry by ID, or ``None``."""
        entry = self._by_id.get(evidence_id)
        if entry is None:
            return None
        return Evidence.model_validate(entry.model_dump())

    def all(self) -> tuple[Evidence, ...]:
        """Return defensive copies of all stored entries in ingestion order."""
        return tuple(Evidence.model_validate(e.model_dump()) for e in self._entries)

    def to_investigation_evidence(self) -> list[Evidence]:
        """Return defensive copies formatted for ``Package.investigation.evidence``."""
        return [Evidence.model_validate(e.model_dump()) for e in self._entries]

    def injection_flags(self) -> tuple[InjectionFlag, ...]:
        """Return all collected injection flags."""
        return tuple(InjectionFlag.model_validate(f.model_dump()) for f in self._flags)

    @property
    def masked_count(self) -> int:
        return self._masked_count

    def contains_quote(self, evidence_id: str, quote: str) -> bool:
        """Whitespace-normalized substring check against stored masked text."""
        entry = self._by_id.get(evidence_id)
        if entry is None or not quote.strip():
            return False
        return _normalize_ws(quote) in _normalize_ws(entry.content)
