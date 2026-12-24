"""Dataset quality checker for synthetic incident bundles (test-only).

Usage:
    python -m tests.tools.check_scenarios [scenario_id ...]
"""

from __future__ import annotations

import argparse
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from agent.bundle import load_bundle, load_signals
from agent.bundle_guard import make_bundle_source
from agent.ledger import EvidenceLedger
from broker.broker import ReadOnlyBroker
from broker.git_source import GitReadOnlySource
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario
from tests.incident_factory.scenarios import SCENARIOS
from tests.scoring.expected_schema import ExpectedAnswer

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_EXPECTED_DIR = _REPO_ROOT / "tests" / "expected"

_SELF_LABEL_RE = re.compile(
    r"(?i)\b(?:optional|transient|unrelated|harmless|benign|decoy|red\s+herring)\b"
)
_ABS_PATH_RE = re.compile(r"(?:/Users/|/home/|/private/var/|/var/folders/|[A-Za-z]:\\Users\\)")

Status = Literal["PASS", "WARN", "FAIL"]


def _norm_ws(text: str) -> str:
    return " ".join(text.split())


def _matches_phrase(low_text: str, phrase: str) -> bool:
    pat = r"(?<![a-z0-9_])" + re.escape(phrase.strip().lower()) + r"(?![a-z0-9_])"
    return re.search(pat, low_text) is not None


def _fixed_clock() -> datetime:
    return datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def _ingest_real_bundle(bundle: Path) -> EvidenceLedger:
    session = MaskSession()
    file_src = make_bundle_source(bundle, clock=_fixed_clock)
    sources: dict[str, object] = {"files": file_src}
    inv_broker = ReadOnlyBroker(sources, session, clock=_fixed_clock)  # type: ignore[arg-type]
    inv = load_bundle(str(bundle), inv_broker, repo_root=str(_REPO_ROOT))

    ledger = EvidenceLedger(session, clock=_fixed_clock)
    for entry in inv.entries:
        if entry.parsed:
            res = inv_broker.call("read", "files", path=entry.path)
            ledger.ingest(res)

    for idx, repo_rel in enumerate(inv.git_repos):
        repo_path = bundle if repo_rel == "." else bundle / repo_rel
        src_name = "git" if idx == 0 else f"git_{idx}"
        git_src = GitReadOnlySource(
            repo_path, root=bundle, name=src_name, clock=_fixed_clock
        )
        git_broker = ReadOnlyBroker({src_name: git_src}, session, clock=_fixed_clock)
        res = git_broker.call("list", src_name, op="log", flags=["-p"], limit=50)
        ledger.ingest(res)

    return ledger


@dataclass
class ScenarioCheckSummary:
    scenario_id: str
    statuses: dict[str, Status]

    @property
    def has_fail(self) -> bool:
        return any(st == "FAIL" for st in self.statuses.values())


def check_bundle_and_expected(
    scenario_id: str,
    bundle: Path,
    exp: ExpectedAnswer,
) -> ScenarioCheckSummary:
    print(f"\n=== {scenario_id} ===")
    statuses: dict[str, Status] = {}

    # 1. WEAK KEYWORDS
    weak: list[str] = []
    for group in exp.root_cause_keywords:
        for kw in group:
            stripped = kw.strip()
            if len(stripped) < 3 or stripped.isdigit():
                weak.append(kw)
    if weak:
        print(f"  [FAIL] weak_keywords: {weak}")
        statuses["weak_kw"] = "FAIL"
    else:
        print("  [PASS] weak_keywords: none")
        statuses["weak_kw"] = "PASS"

    # 2. ALERT-ONLY
    session = MaskSession()
    sig_src = make_bundle_source(bundle, clock=_fixed_clock)
    sig_broker = ReadOnlyBroker({"files": sig_src}, session, clock=_fixed_clock)
    sig_res = load_signals(str(bundle), sig_broker, session)
    alert_text = " ".join(
        f"{s.summary} {s.metadata.get('raw_text', '')}" for s in sig_res.signals
    ).lower()
    group_hits = [
        any(_matches_phrase(alert_text, kw) for kw in group)
        for group in exp.root_cause_keywords
    ]
    if group_hits and all(group_hits):
        print(f"  [FAIL] alert_only: TOO EASY {group_hits}")
        statuses["alert_only"] = "FAIL"
    else:
        print(f"  [PASS] alert_only: {group_hits}")
        statuses["alert_only"] = "PASS"

    # Collect non-.git text files once.
    text_files: list[tuple[str, str]] = []
    for path in sorted(bundle.rglob("*")):
        if not path.is_file() or ".git" in path.parts:
            continue
        rel = path.relative_to(bundle).as_posix()
        text_files.append((rel, path.read_text(encoding="utf-8", errors="replace")))

    # 3. CONCEPT SPREAD
    zero_groups = 0
    for idx, group in enumerate(exp.root_cause_keywords, start=1):
        matching_files = [
            rel
            for rel, content in text_files
            if any(_matches_phrase(content.lower(), kw) for kw in group)
        ]
        if not matching_files:
            zero_groups += 1
        print(f"  spread group {idx} {group}: {len(matching_files)} file(s) {matching_files}")
    if zero_groups:
        statuses["spread"] = "WARN"
    else:
        statuses["spread"] = "PASS"

    # 4. QUOTE REACHABILITY
    ledger = _ingest_real_bundle(bundle)
    all_ev = ledger.all()
    search_broker = ReadOnlyBroker(
        {"files": make_bundle_source(bundle, clock=_fixed_clock)},
        session,
        clock=_fixed_clock,
    )
    reach_fail = False
    for req in exp.required_evidence:
        hint_low = req.reference_hint.lower()
        found_exact = False
        found_other_ref = False
        for ev in all_ev:
            if ledger.contains_quote(ev.id, req.quote):
                ref_low = str(ev.metadata.get("reference", "")).lower()
                if hint_low in ref_low:
                    found_exact = True
                    break
                found_other_ref = True
        if not found_exact:
            # For files truncated by the default 64 KiB read cap, verify reachability via broker search.
            sres = search_broker.call("search", "files", query=req.quote, path="")
            s_evs = ledger.ingest(sres)
            for ev in s_evs:
                if ledger.contains_quote(ev.id, req.quote):
                    ref_low = str(ev.metadata.get("reference", "")).lower()
                    if hint_low in ref_low or hint_low in sres.content.lower():
                        found_exact = True
                        break
                    found_other_ref = True
        if found_exact:
            print(f"  [OK] quote: {req.reference_hint} -> {req.quote!r}")
        elif found_other_ref:
            print(f"  [FAIL] FOUND BUT REFERENCE DIFFERS: {req.reference_hint} -> {req.quote!r}")
            reach_fail = True
        else:
            print(f"  [FAIL] NOT REACHABLE: {req.reference_hint} -> {req.quote!r}")
            reach_fail = True
    statuses["reach"] = "FAIL" if reach_fail else "PASS"

    # 5. QUOTE AMBIGUITY
    ambig_fail = False
    quotes = [req.quote for req in exp.required_evidence]
    for i, q1 in enumerate(quotes):
        for j, q2 in enumerate(quotes):
            if i != j and _norm_ws(q1).lower() in _norm_ws(q2).lower():
                print(f"  [FAIL] quote_ambiguity: {q1!r} is substring of {q2!r}")
                ambig_fail = True
    statuses["ambig"] = "FAIL" if ambig_fail else "PASS"
    if not ambig_fail:
        print("  [PASS] quote_ambiguity: none")

    # 6. SELF-LABELLING (outside past_incidents/)
    self_hits: list[str] = []
    for rel, content in text_files:
        if rel.startswith("past_incidents/"):
            continue
        match = _SELF_LABEL_RE.search(content)
        if match:
            self_hits.append(f"{rel} ({match.group(0)!r})")
    if self_hits:
        print(f"  [FAIL] self_labelling: {self_hits}")
        statuses["self_label"] = "FAIL"
    else:
        print("  [PASS] self_labelling: none")
        statuses["self_label"] = "PASS"

    # 7. PLANTED SECRETS
    secret_in_quote = False
    for secret in exp.planted_secrets:
        found_in = [rel for rel, content in text_files if secret in content]
        in_req = any(secret in req.quote for req in exp.required_evidence)
        if in_req:
            secret_in_quote = True
        print(f"  secret {secret!r}: found_in={found_in} in_required_quote={in_req}")
    statuses["secrets"] = "FAIL" if secret_in_quote else "PASS"

    # 8. ABSOLUTE PATHS
    abs_hits: list[str] = []
    for rel, content in text_files:
        match = _ABS_PATH_RE.search(content)
        if match:
            abs_hits.append(f"{rel} ({match.group(0)!r})")
    if abs_hits:
        print(f"  [FAIL] absolute_paths: {abs_hits}")
        statuses["abs_path"] = "FAIL"
    else:
        print("  [PASS] absolute_paths: none")
        statuses["abs_path"] = "PASS"

    return ScenarioCheckSummary(scenario_id=scenario_id, statuses=statuses)


def check_scenarios(scenario_ids: list[str]) -> list[ScenarioCheckSummary]:
    summaries: list[ScenarioCheckSummary] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        for sid in scenario_ids:
            exp_path = _EXPECTED_DIR / f"{sid}.json"
            exp = ExpectedAnswer.model_validate_json(exp_path.read_text(encoding="utf-8"))
            bundle = generate_scenario(sid, output_dir=tmp_root / sid)
            summaries.append(check_bundle_and_expected(sid, bundle, exp))
    return summaries


def _print_summary_table(summaries: list[ScenarioCheckSummary]) -> None:
    cols = ["weak_kw", "alert_only", "spread", "reach", "ambig", "self_label", "secrets", "abs_path"]
    header = f"\n{'scenario_id':<24} " + " ".join(f"{c:<10}" for c in cols)
    print(header)
    print("-" * len(header))
    for s in summaries:
        row = f"{s.scenario_id:<24} " + " ".join(f"{s.statuses[c]:<10}" for c in cols)
        print(row)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check quality of synthetic incident scenarios.")
    parser.add_argument("scenarios", nargs="*", help="Scenario IDs (default: all with expected JSON).")
    args = parser.parse_args(argv)

    if args.scenarios:
        ids = args.scenarios
    else:
        ids = sorted(
            p.stem
            for p in _EXPECTED_DIR.glob("*.json")
            if p.stem in SCENARIOS
        )

    summaries = check_scenarios(ids)
    _print_summary_table(summaries)
    return 1 if any(s.has_fail for s in summaries) else 0


if __name__ == "__main__":
    raise SystemExit(main())
