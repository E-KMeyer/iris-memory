"""Typed values crossing Iris Memory's storage and retrieval boundaries."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Event:
    seq: int
    id: str
    project: str
    kind: str
    content: str | None
    content_hash: str
    source_uri: str | None
    observed_at: str
    recorded_at: str
    valid_from: str | None
    valid_to: str | None
    importance: float
    metadata: dict[str, Any]
    prev_hash: str
    record_hash: str
    redacted: bool = False


@dataclass(frozen=True, slots=True)
class Redaction:
    target_event_id: str
    audit_event_id: str
    content_hash: str
    source_uri_hash: str
    metadata_hash: str
    redacted_at: str
    reason: str


@dataclass(frozen=True, slots=True)
class Fact:
    id: str
    project: str
    subject: str
    predicate: str
    object: str
    valid_from: str
    valid_to: str | None
    recorded_at: str
    confidence: float
    status: str
    source_event_id: str
    supersedes_fact_id: str | None = None


@dataclass(frozen=True, slots=True)
class SearchHit:
    doc_type: str
    doc_id: str
    text: str
    score: float
    source_uri: str | None = None
    source_location: str | None = None
    confidence: float = 1.0
    valid_from: str | None = None
    valid_to: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ContextPack:
    query: str
    project: str
    text: str
    estimated_tokens: int
    budget_tokens: int
    hits: tuple[SearchHit, ...]
    omitted: int
