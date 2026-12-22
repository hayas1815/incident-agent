"""Pure, deterministic dependency graph built solely from ledger Evidence.

Edge direction convention: an edge ``A -> B`` means ``B`` depends on ``A``
(``A`` is upstream of ``B``). This module performs no file, network, or
subprocess I/O. Every edge carries ledger evidence IDs.
"""

from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass
from typing import Any, Literal, Sequence

import networkx as nx
from sqlglot import exp, parse

from agent.schemas import DependencyTrace, Evidence

Basis = Literal["lineage", "sql", "task_order"]
MatchReason = Literal["exact", "last_segment", "token_overlap"]

MAX_NODES = 10_000
MAX_EDGES = 50_000

_NODE_NAME_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_LINEAGE_KEYS = frozenset(
    {
        "edges",
        "nodes",
        "upstream",
        "downstream",
        "inputs",
        "outputs",
        "depends_on",
        "parents",
        "children",
        "lineage",
    }
)
_LINEAGE_TEXT_HINT_RE = re.compile(
    r'"(?:edges|nodes|upstream|downstream|inputs|outputs|depends_on|parents|children|lineage)"\s*:'
)
_IDENT_PART = r"[A-Za-z_][A-Za-z0-9_]*"
_SHIFT_CHAIN_RE = re.compile(
    rf"\b({_IDENT_PART}(?:\s*>>\s*{_IDENT_PART})+)\b"
)
_SET_DOWNSTREAM_RE = re.compile(
    rf"\b({_IDENT_PART})\.set_downstream\(\s*({_IDENT_PART})\s*\)"
)
_SET_UPSTREAM_RE = re.compile(
    rf"\b({_IDENT_PART})\.set_upstream\(\s*({_IDENT_PART})\s*\)"
)
_SQL_REF_EXT_RE = re.compile(r"([A-Za-z0-9_.-]+)\.sql\b", re.IGNORECASE)
_DIFF_FILE_RE = re.compile(r"^\+\+\+\s+b/(.+)$", re.MULTILINE)
_SQL_START_RE = re.compile(
    r"(?im)^\s*(?:WITH\b|SELECT\b|CREATE\b|INSERT\b|MERGE\b|UPDATE\b)"
)
_REF_PATH_SPLIT_RE = re.compile(r"[\s\[]")


@dataclass(frozen=True)
class EdgeInfo:
    """Directed dependency edge ``source -> target`` (``target`` depends on ``source``)."""

    source: str
    target: str
    evidence_ids: tuple[str, ...]
    basis: Basis
    description: str


@dataclass(frozen=True)
class ResolveCandidate:
    """Candidate graph node matching a query name."""

    node: str
    reason: MatchReason


@dataclass(frozen=True)
class SharedAncestor:
    """Common upstream ancestor shared by a set of symptomatic nodes.

    Candidate origin only, not a confirmed root cause.
    """

    node: str
    max_distance: int
    total_distance: int
    evidence_ids: tuple[str, ...]


def _normalize_node_name(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().strip("`'\"").strip().lower()
    if not cleaned:
        return None
    if not _NODE_NAME_RE.match(cleaned):
        return None
    return cleaned


def _last_segment(node: str) -> str:
    return node.rsplit(".", 1)[-1].rsplit("/", 1)[-1].rsplit(":", 1)[-1]


def _tokens(name: str) -> set[str]:
    return {tok for tok in re.split(r"[_.:/-]+", name.lower()) if tok}


def _file_stem_from_reference(reference: str) -> str | None:
    base = _REF_PATH_SPLIT_RE.split(reference.strip(), maxsplit=1)[0]
    if not base:
        return None
    filename = base.rsplit("/", 1)[-1]
    if "." in filename:
        filename = filename.rsplit(".", 1)[0]
    return _normalize_node_name(filename)


def _strip_diff_for_parsing(text: str) -> tuple[str, str | None]:
    """Return non-removed lines (context and '+') and optional SQL file stem.

    Lines starting with '-' (removed lines in unified diffs) are never parsed.
    """
    is_diff = any(
        line.startswith("diff --git ")
        or line.startswith("@@ ")
        or line.startswith("+++ ")
        or line.startswith("--- ")
        for line in text.splitlines()
    )
    if not is_diff:
        return text, None

    file_stem: str | None = None
    kept: list[str] = []
    for line in text.splitlines():
        if line.startswith("+++ b/"):
            m = _SQL_REF_EXT_RE.search(line[6:])
            if m:
                file_stem = _normalize_node_name(m.group(1).rsplit("/", 1)[-1])
            continue
        if line.startswith(("--- ", "diff --git ", "index ", "@@ ", "commit ", "Author:", "Date:")):
            continue
        if line.startswith("-"):
            continue
        if line.startswith("+"):
            kept.append(line[1:])
        else:
            kept.append(line)
    return "\n".join(kept), file_stem


def _strip_python_comments(text: str) -> str:
    lines: list[str] = []
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("#") or stripped.startswith("-"):
            continue
        if stripped.startswith("+"):
            line = stripped[1:]
        code = line.split("#", 1)[0]
        lines.append(code)
    return "\n".join(lines)


class _GraphBuilder:
    def __init__(self) -> None:
        self.graph: nx.DiGraph = nx.DiGraph()
        self.edge_meta: dict[tuple[str, str, Basis], tuple[set[str], str]] = {}
        self.warnings: list[str] = []
        self._node_cap_warned = False
        self._edge_cap_warned = False

    def _warn(self, msg: str) -> None:
        if msg not in self.warnings:
            self.warnings.append(msg)

    def add_node(self, raw_name: Any, ev_id: str) -> str | None:
        norm = _normalize_node_name(raw_name)
        if norm is None:
            if isinstance(raw_name, str) and raw_name.strip():
                snippet = raw_name.strip()[:60]
                self._warn(f"{ev_id}: skipped invalid node name {snippet!r}")
            return None
        if norm not in self.graph:
            if self.graph.number_of_nodes() >= MAX_NODES:
                if not self._node_cap_warned:
                    self._warn(f"node cap ({MAX_NODES}) reached; additional nodes skipped")
                    self._node_cap_warned = True
                return None
            self.graph.add_node(norm)
        return norm

    def add_edge(
        self,
        raw_source: Any,
        raw_target: Any,
        ev_id: str,
        basis: Basis,
        description: str,
    ) -> None:
        src = self.add_node(raw_source, ev_id)
        dst = self.add_node(raw_target, ev_id)
        if src is None or dst is None or src == dst:
            return
        key = (src, dst, basis)
        if key in self.edge_meta:
            ids, _ = self.edge_meta[key]
            ids.add(ev_id)
            return
        if len(self.edge_meta) >= MAX_EDGES:
            if not self._edge_cap_warned:
                self._warn(f"edge cap ({MAX_EDGES}) reached; additional edges skipped")
                self._edge_cap_warned = True
            return
        self.edge_meta[key] = ({ev_id}, description)
        self.graph.add_edge(src, dst)

    def _as_name_list(self, val: Any) -> list[str]:
        if isinstance(val, str):
            return [val]
        if isinstance(val, list):
            out: list[str] = []
            for item in val:
                if isinstance(item, str):
                    out.append(item)
                elif isinstance(item, dict):
                    nid = item.get("id") or item.get("name") or item.get("table")
                    if isinstance(nid, str):
                        out.append(nid)
            return out
        return []

    def _extract_lineage_dict(self, data: dict[str, Any], ev_id: str) -> bool:
        found = False
        nodes = data.get("nodes")
        if isinstance(nodes, list):
            found = True
            for item in nodes:
                if isinstance(item, dict):
                    nid = item.get("id") or item.get("name") or item.get("table")
                    if nid is not None:
                        self.add_node(nid, ev_id)
                elif isinstance(item, str):
                    self.add_node(item, ev_id)

        edges = data.get("edges")
        if isinstance(edges, list):
            found = True
            for edge in edges:
                if isinstance(edge, (list, tuple)) and len(edge) == 2:
                    self.add_edge(
                        edge[0], edge[1], ev_id, "lineage", "lineage edge"
                    )
                elif isinstance(edge, dict):
                    pair_keys = (
                        ("source", "target"),
                        ("from", "to"),
                        ("upstream", "downstream"),
                    )
                    for k_src, k_dst in pair_keys:
                        if k_src in edge and k_dst in edge:
                            self.add_edge(
                                edge[k_src],
                                edge[k_dst],
                                ev_id,
                                "lineage",
                                f"lineage {k_src}/{k_dst}",
                            )
                            break

        job_id = data.get("id") or data.get("name") or data.get("job") or data.get("table")
        if isinstance(job_id, str):
            if "upstream" in data:
                found = True
                for up in self._as_name_list(data["upstream"]):
                    self.add_edge(up, job_id, ev_id, "lineage", "lineage upstream")
            if "downstream" in data:
                found = True
                for down in self._as_name_list(data["downstream"]):
                    self.add_edge(job_id, down, ev_id, "lineage", "lineage downstream")
            if "depends_on" in data:
                found = True
                for dep in self._as_name_list(data["depends_on"]):
                    self.add_edge(dep, job_id, ev_id, "lineage", "lineage depends_on")
            if "parents" in data:
                found = True
                for parent in self._as_name_list(data["parents"]):
                    self.add_edge(parent, job_id, ev_id, "lineage", "lineage parents")
            if "children" in data:
                found = True
                for child in self._as_name_list(data["children"]):
                    self.add_edge(job_id, child, ev_id, "lineage", "lineage children")
            if "inputs" in data or "outputs" in data:
                found = True
                for inp in self._as_name_list(data.get("inputs", [])):
                    self.add_edge(inp, job_id, ev_id, "lineage", "lineage inputs")
                for outp in self._as_name_list(data.get("outputs", [])):
                    self.add_edge(job_id, outp, ev_id, "lineage", "lineage outputs")
        elif "inputs" in data and "outputs" in data:
            found = True
            for inp in self._as_name_list(data["inputs"]):
                for outp in self._as_name_list(data["outputs"]):
                    self.add_edge(inp, outp, ev_id, "lineage", "lineage inputs->outputs")

        # Recurse into list of jobs/items if present under a generic wrapper key.
        for key, val in data.items():
            if key in ("edges", "nodes"):
                continue
            if isinstance(val, dict) and any(k in _LINEAGE_KEYS for k in val):
                if self._extract_lineage_dict(val, ev_id):
                    found = True
            elif isinstance(val, list) and val and all(isinstance(x, dict) for x in val):
                for item in val:
                    if any(k in _LINEAGE_KEYS for k in item):
                        if self._extract_lineage_dict(item, ev_id):
                            found = True
        return found

    def extract_lineage(self, ev: Evidence) -> None:
        text = ev.content.strip()
        if not text:
            return
        if text[0] not in "{[":
            return
        try:
            parsed = json.loads(text)
        except (ValueError, RecursionError):
            if _LINEAGE_TEXT_HINT_RE.search(text):
                self._warn(
                    f"{ev.id}: lineage-like JSON failed to parse (possibly truncated)"
                )
            return

        if isinstance(parsed, dict):
            self._extract_lineage_dict(parsed, ev.id)
        elif isinstance(parsed, list):
            for item in parsed:
                if isinstance(item, dict) and any(k in _LINEAGE_KEYS for k in item):
                    self._extract_lineage_dict(item, ev.id)

    def _table_name_from_expr(self, tbl: exp.Table) -> str | None:
        parts = [p for p in (tbl.catalog, tbl.db, tbl.name) if p]
        if not parts:
            return None
        return ".".join(parts)

    def extract_sql(self, ev: Evidence) -> None:
        ref = str(ev.metadata.get("reference", ""))
        cleaned, diff_stem = _strip_diff_for_parsing(ev.content)
        is_sql_ref = bool(_SQL_REF_EXT_RE.search(ref)) or diff_stem is not None
        if not is_sql_ref:
            if not _SQL_START_RE.search(cleaned):
                return
            # Only treat non-.sql text as SQL when it has explicit DML/DDL keywords
            # and does not look like JSON.
            if ev.content.lstrip().startswith(("{", "[")):
                return

        if is_sql_ref and diff_stem is None:
            diff_stem = _file_stem_from_reference(ref)

        # In git commit/show blocks, isolate lines that look like SQL statements.
        sql_text = cleaned
        if "+++" not in ev.content and ev.kind == "git_commit":
            sql_lines = [
                ln for ln in cleaned.splitlines()
                if re.search(r"\b(?:SELECT|FROM|JOIN|CREATE|INSERT|MERGE|WITH|INTO)\b", ln, re.I)
            ]
            if not sql_lines:
                return
            sql_text = "\n".join(sql_lines)

        try:
            statements = parse(sql_text)
        except Exception:
            if is_sql_ref:
                self._warn(f"{ev.id}: unparseable SQL skipped")
            return

        for stmt in statements:
            if stmt is None:
                continue
            target_name: str | None = None
            weak_basis = False
            if isinstance(stmt, (exp.Create, exp.Insert, exp.Merge)):
                target_tbl = stmt.find(exp.Table)
                if target_tbl is not None:
                    target_name = self._table_name_from_expr(target_tbl)
            elif isinstance(stmt, exp.Select) and diff_stem:
                target_name = diff_stem
                weak_basis = True

            if not target_name:
                continue

            cte_names = {
                cte.alias_or_name.lower()
                for cte in stmt.find_all(exp.CTE)
                if cte.alias_or_name
            }
            for tbl in stmt.find_all(exp.Table):
                raw_name = self._table_name_from_expr(tbl)
                if not raw_name:
                    continue
                if raw_name.lower() in cte_names:
                    continue
                if raw_name.lower() == target_name.lower():
                    continue
                desc = (
                    "sql dependency from bare SELECT (weaker basis)"
                    if weak_basis
                    else "sql dependency"
                )
                self.add_edge(raw_name, target_name, ev.id, "sql", desc)

    def extract_task_order(self, ev: Evidence) -> None:
        if ev.content.lstrip().startswith(("{", "[")):
            return
        code = _strip_python_comments(ev.content)
        for match in _SHIFT_CHAIN_RE.finditer(code):
            parts = [p.strip() for p in match.group(1).split(">>")]
            for left, right in zip(parts, parts[1:]):
                self.add_edge(left, right, ev.id, "task_order", "task_order >>")
        for match in _SET_DOWNSTREAM_RE.finditer(code):
            self.add_edge(
                match.group(1),
                match.group(2),
                ev.id,
                "task_order",
                "task_order set_downstream",
            )
        for match in _SET_UPSTREAM_RE.finditer(code):
            self.add_edge(
                match.group(2),
                match.group(1),
                ev.id,
                "task_order",
                "task_order set_upstream",
            )


class DependencyGraph:
    """Deterministic, cycle-safe dependency graph built from ledger Evidence."""

    def __init__(
        self,
        graph: nx.DiGraph,
        edge_meta: dict[tuple[str, str, Basis], tuple[set[str], str]],
        warnings: list[str],
    ) -> None:
        self._graph = graph
        self._edges: tuple[EdgeInfo, ...] = tuple(
            EdgeInfo(
                source=src,
                target=dst,
                evidence_ids=tuple(sorted(ids)),
                basis=basis,
                description=desc,
            )
            for (src, dst, basis), (ids, desc) in sorted(edge_meta.items())
        )
        self._warnings = list(warnings)
        self._check_ambiguous_short_names()
        self.warnings: tuple[str, ...] = tuple(self._warnings)
        self.reason: str | None = (
            "no lineage evidence ingested" if graph.number_of_nodes() == 0 else None
        )

    def _check_ambiguous_short_names(self) -> None:
        by_short: dict[str, list[str]] = {}
        for node in sorted(self._graph.nodes()):
            short = _last_segment(node)
            by_short.setdefault(short, []).append(node)
        for short, nodes in sorted(by_short.items()):
            if len(nodes) > 1:
                msg = f"ambiguous short name '{short}' matches {nodes}; not merged"
                if msg not in self._warnings:
                    self._warnings.append(msg)

    @property
    def nodes(self) -> tuple[str, ...]:
        return tuple(sorted(self._graph.nodes()))

    @property
    def edges(self) -> tuple[EdgeInfo, ...]:
        return self._edges

    def resolve(self, name: str) -> tuple[ResolveCandidate, ...]:
        """Resolve ``name`` to matching candidate nodes without auto-merging non-exact."""
        norm = _normalize_node_name(name)
        if norm is None or self._graph.number_of_nodes() == 0:
            return ()
        if norm in self._graph:
            return (ResolveCandidate(node=norm, reason="exact"),)

        short = _last_segment(norm)
        last_seg_hits = [
            ResolveCandidate(node=n, reason="last_segment")
            for n in sorted(self._graph.nodes())
            if _last_segment(n) == short
        ]
        if last_seg_hits:
            return tuple(last_seg_hits)

        query_toks = _tokens(norm)
        if not query_toks:
            return ()
        scored: list[tuple[int, str]] = []
        for n in sorted(self._graph.nodes()):
            overlap = len(query_toks & _tokens(n))
            if overlap > 0:
                scored.append((-overlap, n))
        scored.sort()
        return tuple(ResolveCandidate(node=n, reason="token_overlap") for _, n in scored)

    def _exact_node(self, name: str) -> str | None:
        norm = _normalize_node_name(name)
        if norm is None:
            return None
        if norm in self._graph:
            return norm
        cands = self.resolve(norm)
        if len(cands) == 1 and cands[0].reason == "last_segment":
            return cands[0].node
        return None

    def _bfs_ordered(
        self,
        start: str,
        *,
        reverse: bool,
        depth: int | None = None,
    ) -> dict[str, int]:
        if start not in self._graph:
            return {}
        visited: dict[str, int] = {}
        queue: deque[tuple[str, int]] = deque([(start, 0)])
        seen: set[str] = {start}
        while queue:
            cur, dist = queue.popleft()
            if depth is not None and dist >= depth:
                continue
            neighbors = (
                sorted(self._graph.predecessors(cur))
                if reverse
                else sorted(self._graph.successors(cur))
            )
            for nxt in neighbors:
                if nxt in seen:
                    continue
                seen.add(nxt)
                visited[nxt] = dist + 1
                queue.append((nxt, dist + 1))
        return visited

    def upstream(self, node: str, depth: int | None = None) -> tuple[str, ...]:
        """Return upstream ancestors ordered by distance (nearest first), then name."""
        canon = self._exact_node(node)
        if canon is None:
            return ()
        dists = self._bfs_ordered(canon, reverse=True, depth=depth)
        return tuple(n for n, _ in sorted(dists.items(), key=lambda kv: (kv[1], kv[0])))

    def downstream(self, node: str, depth: int | None = None) -> tuple[str, ...]:
        """Return downstream dependents ordered by distance (nearest first), then name."""
        canon = self._exact_node(node)
        if canon is None:
            return ()
        dists = self._bfs_ordered(canon, reverse=False, depth=depth)
        return tuple(n for n, _ in sorted(dists.items(), key=lambda kv: (kv[1], kv[0])))

    def blast_radius(self, node: str) -> tuple[str, ...]:
        """Return all downstream nodes affected by ``node``, sorted."""
        return tuple(sorted(self.downstream(node, depth=None)))

    def path(self, a: str, b: str) -> tuple[str, ...]:
        """Return the shortest directed path from ``a`` to ``b`` (empty if none)."""
        src = self._exact_node(a)
        dst = self._exact_node(b)
        if src is None or dst is None:
            return ()
        try:
            return tuple(nx.shortest_path(self._graph, src, dst))
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return ()

    def edges_for(self, node: str) -> tuple[EdgeInfo, ...]:
        """Return all incident edges for ``node``, sorted deterministically."""
        canon = self._exact_node(node)
        if canon is None:
            return ()
        return tuple(
            e for e in self._edges if e.source == canon or e.target == canon
        )

    def root_candidates(self, symptomatic_nodes: Sequence[str]) -> tuple[str, ...]:
        """Return symptomatic nodes with no symptomatic ancestor.

        These are candidate origins among the symptomatic set, not conclusions.
        """
        canon_set = {
            c for raw in symptomatic_nodes if (c := self._exact_node(raw)) is not None
        }
        if not canon_set:
            return ()
        origins: list[str] = []
        for node in sorted(canon_set):
            ancestors = set(self._bfs_ordered(node, reverse=True).keys())
            if ancestors.isdisjoint(canon_set):
                origins.append(node)
        return tuple(origins)

    def shared_upstream(self, nodes: Sequence[str]) -> tuple[SharedAncestor, ...]:
        """Return ALL common ancestors strictly outside ``nodes``, ranked by distance.

        These are candidate shared origins, not conclusions.
        """
        canon_list = sorted(
            {c for raw in nodes if (c := self._exact_node(raw)) is not None}
        )
        if len(canon_list) < 2:
            return ()
        canon_set = set(canon_list)
        dist_maps = [self._bfs_ordered(n, reverse=True) for n in canon_list]
        common = set.intersection(*(set(dm.keys()) for dm in dist_maps)) - canon_set
        if not common:
            return ()

        results: list[SharedAncestor] = []
        for anc in sorted(common):
            dists = [dm[anc] for dm in dist_maps]
            ev_ids: set[str] = set()
            for e in self._edges:
                if e.source == anc or e.target == anc:
                    ev_ids.update(e.evidence_ids)
            results.append(
                SharedAncestor(
                    node=anc,
                    max_distance=max(dists),
                    total_distance=sum(dists),
                    evidence_ids=tuple(sorted(ev_ids)),
                )
            )
        results.sort(key=lambda s: (s.max_distance, s.total_distance, s.node))
        return tuple(results)

    def to_dependency_trace(self, node: str) -> tuple[DependencyTrace, tuple[str, ...]]:
        """Return ``(DependencyTrace, cited_evidence_ids)`` for ``node``."""
        canon = self._exact_node(node)
        if canon is None:
            return DependencyTrace(upstream=[], downstream=[]), ()
        up = list(self.upstream(canon))
        down = list(self.downstream(canon))
        touched = set(up) | set(down) | {canon}
        ev_ids: set[str] = set()
        for e in self._edges:
            if e.source in touched and e.target in touched:
                ev_ids.update(e.evidence_ids)
        return DependencyTrace(upstream=up, downstream=down), tuple(sorted(ev_ids))

    def to_json(self) -> str:
        """Return canonical deterministic JSON representation of the graph."""
        payload = {
            "nodes": list(self.nodes),
            "edges": [
                {
                    "source": e.source,
                    "target": e.target,
                    "evidence_ids": list(e.evidence_ids),
                    "basis": e.basis,
                    "description": e.description,
                }
                for e in self._edges
            ],
            "warnings": list(self.warnings),
            "reason": self.reason,
        }
        return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False)


def build_graph(evidence: Sequence[Evidence]) -> DependencyGraph:
    """Build a deterministic ``DependencyGraph`` solely from ledger ``Evidence``."""
    builder = _GraphBuilder()
    for ev in evidence:
        builder.extract_lineage(ev)
        builder.extract_sql(ev)
        builder.extract_task_order(ev)
    return DependencyGraph(builder.graph, builder.edge_meta, builder.warnings)
