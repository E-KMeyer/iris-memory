"""Budget-aware hybrid retrieval over text, time and Graphify paths."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from .adapters.graphify import refresh_learning_staleness
from .models import SearchHit
from .store import MemoryStore, canonical_json, normalize_timestamp, utc_now

CONFIDENCE_SCORE = {"EXTRACTED": 1.0, "INFERRED": 0.65, "AMBIGUOUS": 0.35}


@dataclass(frozen=True, slots=True)
class SemanticMatch:
    doc_type: str
    doc_id: str
    score: float


class SemanticBackend(Protocol):
    """Optional vector backend; the deterministic core does not require one."""

    def search(self, query: str, *, project: str, limit: int) -> Iterable[SemanticMatch]: ...


def _fts_query(text: str) -> str:
    terms = re.findall(r"\w+", text.casefold(), flags=re.UNICODE)
    terms = list(dict.fromkeys(term for term in terms if term))
    if not terms:
        return ""
    return " OR ".join('"' + term.replace('"', '""') + '"' for term in terms[:24])


def _as_of(value: str | None) -> str:
    return normalize_timestamp(value, end_of_day=True) if value else utc_now()


def _is_valid(valid_from: str | None, valid_to: str | None, at: str) -> bool:
    return (valid_from is None or valid_from <= at) and (valid_to is None or at < valid_to)


def _summary_event_ids(connection, row, project: str) -> list[str] | None:
    event_ids: list[str] = []
    pending = [row]
    seen: set[str] = set()
    while pending:
        current = pending.pop()
        if current["id"] in seen:
            return None
        seen.add(current["id"])
        try:
            event_ids.extend(json.loads(current["source_event_ids_json"]))
            child_ids = json.loads(current["source_summary_ids_json"])
        except (TypeError, json.JSONDecodeError):
            return None
        for child_id in child_ids:
            child = connection.execute(
                "SELECT * FROM summaries WHERE id = ? AND project = ?",
                (child_id, project),
            ).fetchone()
            if child is None:
                return None
            pending.append(child)
    return event_ids


class HybridRetriever:
    """Fuse FTS, optional dense retrieval and shallow graph traversal.

    Retrieval is scoped before ranking. Scores from incompatible systems are
    combined by reciprocal rank, never added raw.
    """

    def __init__(
        self,
        store: MemoryStore,
        *,
        semantic_backend: SemanticBackend | None = None,
    ) -> None:
        self.store = store
        self.semantic_backend = semantic_backend

    def _lexical(
        self,
        query: str,
        *,
        project: str,
        at: str,
        limit: int,
    ) -> list[tuple[str, str]]:
        expression = _fts_query(query)
        if not expression:
            return []
        visible: list[tuple[str, str]] = []
        offset = 0
        batch_size = max(64, limit)
        while len(visible) < limit:
            with self.store._connect() as connection:
                rows = connection.execute(
                    """
                    SELECT doc_type, doc_id
                    FROM search_fts
                    WHERE search_fts MATCH ? AND project = ?
                    ORDER BY bm25(search_fts), doc_type, doc_id
                    LIMIT ? OFFSET ?
                    """,
                    (expression, project, batch_size, offset),
                ).fetchall()
            if not rows:
                break
            for row in rows:
                key = (row["doc_type"], row["doc_id"])
                if self._resolve(*key, project=project, at=at) is not None:
                    visible.append(key)
                    if len(visible) >= limit:
                        break
            offset += len(rows)
            if len(rows) < batch_size:
                break
        return visible

    def _resolve(
        self,
        doc_type: str,
        doc_id: str,
        *,
        project: str,
        at: str,
    ) -> SearchHit | None:
        with self.store._connect() as connection:
            if doc_type == "event":
                row = connection.execute(
                    """
                    SELECT e.*, c.content, c.source_uri
                    FROM events e JOIN event_contents c ON c.event_id = e.id
                    WHERE e.id = ? AND e.project = ?
                    """,
                    (doc_id, project),
                ).fetchone()
                if not row or row["kind"] == "fact_evidence":
                    return None
                effective_from = row["valid_from"] or row["observed_at"]
                if not _is_valid(effective_from, row["valid_to"], at):
                    return None
                return SearchHit(
                    doc_type=doc_type,
                    doc_id=doc_id,
                    text=row["content"],
                    score=0.0,
                    source_uri=row["source_uri"],
                    valid_from=effective_from,
                    valid_to=row["valid_to"],
                    metadata={
                        "seq": row["seq"],
                        "kind": row["kind"],
                        "importance": row["importance"],
                    },
                )
            if doc_type == "fact":
                row = connection.execute(
                    """
                    SELECT f.*, c.source_uri
                    FROM facts f
                    JOIN events e ON e.id = f.source_event_id
                    JOIN event_contents c ON c.event_id = e.id
                    WHERE f.id = ? AND f.project = ?
                    """,
                    (doc_id, project),
                ).fetchone()
                if not row or not _is_valid(row["valid_from"], row["valid_to"], at):
                    return None
                evidence_rows = connection.execute(
                    """
                    SELECT l.event_id, l.confidence, c.source_uri
                    FROM fact_evidence_links l
                    JOIN events e ON e.id = l.event_id
                    JOIN event_contents c ON c.event_id = e.id
                    WHERE l.fact_id = ? AND e.project = ?
                    ORDER BY l.linked_at, l.event_id
                    """,
                    (doc_id, project),
                ).fetchall()
                return SearchHit(
                    doc_type=doc_type,
                    doc_id=doc_id,
                    text=f"{row['subject']} — {row['predicate']} → {row['object']}",
                    score=0.0,
                    source_uri=row["source_uri"],
                    confidence=row["confidence"] * (0.7 if row["status"] == "contested" else 1.0),
                    valid_from=row["valid_from"],
                    valid_to=row["valid_to"],
                    metadata={
                        "status": row["status"],
                        "source_event_id": row["source_event_id"],
                        "evidence_event_ids": [item["event_id"] for item in evidence_rows],
                        "evidence_sources": [item["source_uri"] for item in evidence_rows],
                        "supersedes_fact_id": row["supersedes_fact_id"],
                    },
                )
            if doc_type == "graph_node":
                row = connection.execute(
                    """
                    SELECT n.*, i.source_path AS graph_source_path,
                           i.source_digest AS snapshot_digest,
                           i.graph_digest, i.learning_digest, i.source_commit,
                           i.imported_at
                    FROM graph_nodes n
                    JOIN graph_imports i ON i.id = n.import_id
                    WHERE n.id = ? AND n.project = ? AND n.active = 1 AND i.active = 1
                    """,
                    (doc_id, project),
                ).fetchone()
                if not row or row["imported_at"] > at:
                    return None
                learning = json.loads(row["learning_json"])
                if learning:
                    learning = refresh_learning_staleness(learning, row["graph_source_path"])
                return SearchHit(
                    doc_type=doc_type,
                    doc_id=doc_id,
                    text=f"{row['label']} ({row['kind'] or 'concept'})",
                    score=0.0,
                    source_uri=row["source_file"],
                    source_location=row["source_location"],
                    confidence=CONFIDENCE_SCORE.get(row["confidence"], 0.35),
                    metadata={
                        "external_id": row["external_id"],
                        "community": row["community"],
                        "confidence_label": row["confidence"],
                        "learning": learning,
                        "import_id": row["import_id"],
                        "snapshot_digest": row["snapshot_digest"],
                        "graph_digest": row["graph_digest"],
                        "learning_digest": row["learning_digest"],
                        "source_commit": row["source_commit"],
                        "imported_at": row["imported_at"],
                        "graph_source_path": row["graph_source_path"],
                    },
                )
            if doc_type == "graph_edge":
                row = connection.execute(
                    """
                    SELECT e.*, s.label AS source_label, t.label AS target_label,
                           s.source_file AS source_node_file,
                           s.source_location AS source_node_location,
                           t.source_file AS target_node_file,
                           t.source_location AS target_node_location,
                           i.source_digest, i.graph_digest, i.learning_digest,
                           i.source_commit, i.imported_at
                    FROM graph_edges e
                    JOIN graph_nodes s ON s.id = e.source_node_id
                    JOIN graph_nodes t ON t.id = e.target_node_id
                    JOIN graph_imports i ON i.id = e.import_id
                    WHERE e.id = ? AND e.project = ? AND e.active = 1
                      AND s.active = 1 AND t.active = 1 AND i.active = 1
                    """,
                    (doc_id, project),
                ).fetchone()
                if not row or row["imported_at"] > at:
                    return None
                endpoint_sources = {
                    key: str(source_file)
                    + (f":{source_location}" if source_location else "")
                    for key, source_file, source_location in (
                        (
                            "source",
                            row["source_node_file"],
                            row["source_node_location"],
                        ),
                        (
                            "target",
                            row["target_node_file"],
                            row["target_node_location"],
                        ),
                    )
                    if source_file
                }
                return SearchHit(
                    doc_type=doc_type,
                    doc_id=doc_id,
                    text=f"{row['source_label']} — {row['relation']} → {row['target_label']}",
                    score=0.0,
                    source_uri=row["source_file"],
                    source_location=row["source_location"],
                    confidence=CONFIDENCE_SCORE.get(row["confidence"], 0.35),
                    metadata={
                        "source_node_id": row["source_node_id"],
                        "target_node_id": row["target_node_id"],
                        "endpoint_sources": endpoint_sources or None,
                        "confidence_label": row["confidence"],
                        "import_id": row["import_id"],
                        "snapshot_digest": row["source_digest"],
                        "graph_digest": row["graph_digest"],
                        "learning_digest": row["learning_digest"],
                        "source_commit": row["source_commit"],
                        "imported_at": row["imported_at"],
                    },
                )
            if doc_type == "summary":
                row = connection.execute(
                    "SELECT * FROM summaries WHERE id = ? AND project = ?", (doc_id, project)
                ).fetchone()
                if not row:
                    return None
                source_ids = _summary_event_ids(connection, row, project)
                if source_ids is None:
                    return None
                visibility = connection.execute(
                    """
                    SELECT count(*) AS count,
                           sum(
                               CASE WHEN coalesce(valid_from, observed_at, recorded_at) > ?
                                      OR (valid_to IS NOT NULL AND valid_to <= ?)
                                    THEN 1 ELSE 0 END
                           ) AS hidden
                    FROM events e
                    JOIN event_contents c ON c.event_id = e.id
                    WHERE e.project = ?
                      AND e.id IN (SELECT value FROM json_each(?))
                    """,
                    (at, at, project, canonical_json(source_ids)),
                ).fetchone()
                if visibility["count"] != len(source_ids) or visibility["hidden"]:
                    return None
                return SearchHit(
                    doc_type=doc_type,
                    doc_id=doc_id,
                    text=row["text"],
                    score=0.0,
                    metadata={
                        "level": row["level"],
                        "start_seq": row["start_seq"],
                        "end_seq": row["end_seq"],
                        "source_digest": row["source_digest"],
                        "source_event_ids": source_ids,
                    },
                )
        return None

    def _graph_expand(
        self,
        seeds: list[SearchHit],
        *,
        project: str,
        at: str,
        depth: int,
        limit: int,
    ) -> list[tuple[SearchHit, float]]:
        node_seeds: dict[str, float] = {}
        edge_seed_endpoints: list[tuple[tuple[str, ...], float]] = []
        for hit in seeds:
            if hit.doc_type == "graph_node":
                node_seeds[hit.doc_id] = max(node_seeds.get(hit.doc_id, 0.0), hit.score)
            elif hit.doc_type == "graph_edge":
                endpoints: list[str] = []
                for key in ("source_node_id", "target_node_id"):
                    if hit.metadata.get(key):
                        endpoints.append(str(hit.metadata[key]))
                if endpoints:
                    edge_seed_endpoints.append((tuple(endpoints), hit.score))
        # An edge containing the same query text as a matched node must not
        # extend the requested radius by making its far endpoint a second
        # zero-hop origin. Disjoint edge-only matches remain independent seeds.
        for endpoints, score in edge_seed_endpoints:
            if any(endpoint in node_seeds for endpoint in endpoints):
                continue
            for endpoint in endpoints:
                node_seeds[endpoint] = max(node_seeds.get(endpoint, 0.0), score)
        if not node_seeds or depth <= 0:
            return []

        frontier = dict(node_seeds)
        visited = set(node_seeds)
        expanded: list[tuple[SearchHit, float]] = []
        with self.store._connect() as connection:
            for hop in range(1, depth + 1):
                next_frontier: dict[str, float] = {}
                for node_id, seed_score in frontier.items():
                    rows = connection.execute(
                        """
                        SELECT e.id, e.source_node_id, e.target_node_id, e.confidence
                        FROM graph_edges e
                        WHERE e.project = ? AND e.active = 1
                          AND (e.source_node_id = ? OR e.target_node_id = ?)
                        ORDER BY CASE e.confidence
                                     WHEN 'EXTRACTED' THEN 0
                                     WHEN 'INFERRED' THEN 1
                                     ELSE 2
                                 END,
                                 e.relation, e.id
                        LIMIT ?
                        """,
                        (project, node_id, node_id, limit),
                    ).fetchall()
                    for row in rows:
                        confidence = CONFIDENCE_SCORE.get(row["confidence"], 0.35)
                        path_score = seed_score * (0.72**hop) * confidence
                        edge_hit = self._resolve("graph_edge", row["id"], project=project, at=at)
                        if edge_hit:
                            expanded.append((edge_hit, path_score))
                        neighbor = (
                            row["target_node_id"]
                            if row["source_node_id"] == node_id
                            else row["source_node_id"]
                        )
                        if neighbor not in visited:
                            visited.add(neighbor)
                            next_frontier[neighbor] = max(
                                next_frontier.get(neighbor, 0.0), path_score
                            )
                            node_hit = self._resolve("graph_node", neighbor, project=project, at=at)
                            if node_hit:
                                expanded.append((node_hit, path_score))
                        if len(expanded) >= limit:
                            return expanded[:limit]
                frontier = next_frontier
                if not frontier:
                    break
        return expanded[:limit]

    def search(
        self,
        query: str,
        *,
        project: str = "default",
        as_of: str | None = None,
        limit: int = 20,
        candidate_limit: int = 80,
        graph_depth: int = 2,
    ) -> list[SearchHit]:
        if limit < 1 or candidate_limit < limit:
            raise ValueError("candidate_limit must be greater than or equal to limit")
        project = project.strip()
        if not project:
            raise ValueError("project cannot be empty")
        at = _as_of(as_of)
        rankings: list[list[tuple[str, str]]] = []
        lexical = self._lexical(query, project=project, at=at, limit=candidate_limit)
        rankings.append(lexical)
        if self.semantic_backend is not None:
            semantic: list[tuple[str, str]] = []
            for match in self.semantic_backend.search(
                query, project=project, limit=candidate_limit
            ):
                key = (match.doc_type, match.doc_id)
                if self._resolve(*key, project=project, at=at) is not None:
                    semantic.append(key)
            rankings.append(semantic)

        fused: dict[tuple[str, str], float] = {}
        for ranking in rankings:
            for rank, key in enumerate(ranking, 1):
                fused[key] = fused.get(key, 0.0) + 61.0 / (60.0 + rank)

        resolved: list[SearchHit] = []
        for (doc_type, doc_id), score in sorted(fused.items(), key=lambda item: -item[1]):
            hit = self._resolve(doc_type, doc_id, project=project, at=at)
            if hit is None:
                continue
            adjusted = score * (0.7 + 0.3 * hit.confidence)
            if hit.doc_type == "event":
                adjusted *= 0.85 + 0.15 * float(hit.metadata.get("importance", 0.5))
            elif hit.doc_type == "graph_node" and hit.metadata.get("learning"):
                learning = hit.metadata["learning"]
                learning_factor = {
                    "preferred": 1.10,
                    "tentative": 1.02,
                    "contested": 0.85,
                }.get(learning.get("status"), 1.0)
                if learning.get("stale"):
                    learning_factor *= 0.75
                adjusted *= learning_factor
            resolved.append(
                SearchHit(
                    doc_type=hit.doc_type,
                    doc_id=hit.doc_id,
                    text=hit.text,
                    score=adjusted,
                    source_uri=hit.source_uri,
                    source_location=hit.source_location,
                    confidence=hit.confidence,
                    valid_from=hit.valid_from,
                    valid_to=hit.valid_to,
                    metadata=hit.metadata,
                )
            )

        graph_hits = self._graph_expand(
            resolved[: min(20, len(resolved))],
            project=project,
            at=at,
            depth=graph_depth,
            limit=candidate_limit,
        )
        by_key = {(hit.doc_type, hit.doc_id): hit for hit in resolved}
        for hit, score in graph_hits:
            key = (hit.doc_type, hit.doc_id)
            current = by_key.get(key)
            if current and current.score >= score:
                continue
            by_key[key] = SearchHit(
                doc_type=hit.doc_type,
                doc_id=hit.doc_id,
                text=hit.text,
                score=score,
                source_uri=hit.source_uri,
                source_location=hit.source_location,
                confidence=hit.confidence,
                valid_from=hit.valid_from,
                valid_to=hit.valid_to,
                metadata=hit.metadata,
            )
        return sorted(by_key.values(), key=lambda hit: (-hit.score, hit.doc_type, hit.doc_id))[
            :limit
        ]
