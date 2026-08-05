"""Incremental, provenance-preserving multi-resolution summary cache."""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from .store import MemoryStore, canonical_json, sha256_text, utc_now


class Summarizer(Protocol):
    # The name must include the implementation/model/prompt version.
    name: str

    def summarize(self, items: Sequence[str], *, max_chars: int) -> str: ...


class ExtractiveSummarizer:
    """Free deterministic fallback; useful for tests and offline bootstrap."""

    name = "extractive-v1"

    def summarize(self, items: Sequence[str], *, max_chars: int) -> str:
        candidates: list[str] = []
        seen: set[str] = set()
        for item in items:
            for part in re.split(r"(?<=[.!?])\s+|\n+", item.strip()):
                compact = " ".join(part.split())
                key = compact.casefold()
                if compact and key not in seen:
                    seen.add(key)
                    candidates.append(compact)
        if not candidates:
            return ""
        chosen: list[str] = []
        order = list(range(len(candidates)))
        if len(order) > 2:
            order = [0, len(order) - 1, *range(1, len(order) - 1)]
        used = 0
        for index in order:
            candidate = candidates[index]
            extra = len(candidate) + (3 if chosen else 0)
            if used + extra > max_chars:
                continue
            chosen.append(candidate)
            used += extra
        if chosen:
            return " | ".join(chosen)
        return candidates[0][: max(0, max_chars - 1)] + "…"


@dataclass(frozen=True, slots=True)
class ConsolidationReport:
    project: str
    summaries_created: int
    summaries_reused: int
    levels: int
    events_covered: int
    config_digest: str
    high_water_seq: int


@dataclass(slots=True)
class _SummaryNode:
    id: str
    level: int
    start: int
    end: int
    text: str
    text_hash: str
    source_digest: str
    event_ids: list[str]
    child_ids: list[str]
    reused: bool


def _digest(parts: Sequence[str]) -> str:
    return hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()


def consolidate(
    store: MemoryStore,
    *,
    project: str = "default",
    summarizer: Summarizer | None = None,
    leaf_size: int = 16,
    fanout: int = 4,
    max_chars: int = 800,
) -> ConsolidationReport:
    if leaf_size < 2 or fanout < 2 or max_chars < 80:
        raise ValueError("leaf_size/fanout must be >= 2 and max_chars >= 80")
    project = project.strip()
    if not project:
        raise ValueError("project cannot be empty")
    summarizer = summarizer or ExtractiveSummarizer()
    config_digest = _digest(
        ["iris-summary-v2", summarizer.name, str(leaf_size), str(fanout), str(max_chars)]
    )

    # Auto-generated fact evidence is deliberately absent: the temporal facts
    # projection decides which claim is current, avoiding stale claims in prose.
    events = [
        event
        for event in store.iter_events(project=project)
        if event.content is not None and event.kind not in {"fact_evidence", "redaction_audit"}
    ]
    high_water_seq = events[-1].seq if events else 0
    if not events:
        return ConsolidationReport(project, 0, 0, 0, 0, config_digest, 0)

    with store._connect() as connection:
        rows = connection.execute(
            "SELECT * FROM summaries WHERE project = ?", (project,)
        ).fetchall()
        cached = {(row["level"], row["start_seq"], row["end_seq"]): row for row in rows}
        indexed_ids = {
            row[0]
            for row in connection.execute(
                "SELECT doc_id FROM search_fts WHERE project = ? AND doc_type = 'summary'",
                (project,),
            )
        }
        state = connection.execute(
            "SELECT config_digest FROM summary_state WHERE project = ?", (project,)
        ).fetchone()
    config_changed = state is not None and state["config_digest"] != config_digest

    created = reused = 0
    planned: list[_SummaryNode] = []

    def materialize(
        *,
        level: int,
        start: int,
        end: int,
        inputs: Sequence[str],
        source_digest: str,
        event_ids: list[str],
        child_ids: list[str],
    ) -> _SummaryNode:
        nonlocal created, reused
        existing = cached.get((level, start, end))
        cache_valid = bool(
            existing
            and not config_changed
            and existing["config_digest"] == config_digest
            and existing["source_digest"] == source_digest
            and sha256_text(existing["text"]) == existing["text_hash"]
            and existing["id"] in indexed_ids
        )
        if cache_valid:
            reused += 1
            return _SummaryNode(
                id=existing["id"],
                level=level,
                start=start,
                end=end,
                text=existing["text"],
                text_hash=existing["text_hash"],
                source_digest=source_digest,
                event_ids=event_ids,
                child_ids=child_ids,
                reused=True,
            )
        text = summarizer.summarize(inputs, max_chars=max_chars)
        created += 1
        return _SummaryNode(
            id=existing["id"] if existing else f"sum_{uuid.uuid4().hex}",
            level=level,
            start=start,
            end=end,
            text=text,
            text_hash=sha256_text(text),
            source_digest=source_digest,
            event_ids=event_ids,
            child_ids=child_ids,
            reused=False,
        )

    current: list[_SummaryNode] = []
    for offset in range(0, len(events), leaf_size):
        group = events[offset : offset + leaf_size]
        if len(group) < leaf_size:
            break
        node = materialize(
            level=0,
            start=group[0].seq,
            end=group[-1].seq,
            inputs=[event.content for event in group],
            source_digest=_digest([config_digest, "leaf", *(event.record_hash for event in group)]),
            event_ids=[event.id for event in group],
            child_ids=[],
        )
        current.append(node)
        planned.append(node)

    level = 1
    while current:
        parents: list[_SummaryNode] = []
        for offset in range(0, len(current), fanout):
            children = current[offset : offset + fanout]
            if len(children) < fanout:
                break
            parent = materialize(
                level=level,
                start=children[0].start,
                end=children[-1].end,
                inputs=[child.text for child in children],
                source_digest=_digest(
                    [config_digest, "parent", *(child.source_digest for child in children)]
                ),
                event_ids=[],
                child_ids=[child.id for child in children],
            )
            parents.append(parent)
            planned.append(parent)
        current = parents
        if current:
            level += 1

    with store._write() as connection:
        current_high_water = connection.execute(
            """
            SELECT coalesce(max(seq), 0)
            FROM events
            WHERE project = ? AND kind != 'fact_evidence'
            """,
            (project,),
        ).fetchone()[0]
        if current_high_water != high_water_seq:
            raise ValueError("events changed during consolidation; retry the operation")
        if config_changed:
            connection.execute(
                "DELETE FROM search_fts WHERE project = ? AND doc_type = 'summary'",
                (project,),
            )
            connection.execute("DELETE FROM summaries WHERE project = ?", (project,))

        for node in planned:
            connection.execute(
                """
                INSERT INTO summaries(
                    id, project, level, start_seq, end_seq, text, text_hash,
                    source_digest, config_digest, source_event_ids_json,
                    source_summary_ids_json, summarizer, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project, level, start_seq, end_seq) DO UPDATE SET
                    text = excluded.text,
                    text_hash = excluded.text_hash,
                    source_digest = excluded.source_digest,
                    config_digest = excluded.config_digest,
                    source_event_ids_json = excluded.source_event_ids_json,
                    source_summary_ids_json = excluded.source_summary_ids_json,
                    summarizer = excluded.summarizer,
                    created_at = excluded.created_at
                """,
                (
                    node.id,
                    project,
                    node.level,
                    node.start,
                    node.end,
                    node.text,
                    node.text_hash,
                    node.source_digest,
                    config_digest,
                    canonical_json(node.event_ids),
                    canonical_json(node.child_ids),
                    summarizer.name,
                    utc_now(),
                ),
            )
            MemoryStore._index_document(
                connection,
                doc_type="summary",
                doc_id=node.id,
                project=project,
                text=node.text,
            )
        connection.execute(
            """
            INSERT INTO summary_state(project, config_digest, high_water_seq, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(project) DO UPDATE SET
                config_digest = excluded.config_digest,
                high_water_seq = excluded.high_water_seq,
                updated_at = excluded.updated_at
            """,
            (project, config_digest, high_water_seq, utc_now()),
        )

    return ConsolidationReport(
        project=project,
        summaries_created=created,
        summaries_reused=reused,
        levels=level if planned else 0,
        events_covered=(len(events) // leaf_size) * leaf_size,
        config_digest=config_digest,
        high_water_seq=high_water_seq,
    )
