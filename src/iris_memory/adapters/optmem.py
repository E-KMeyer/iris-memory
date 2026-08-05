"""One-way importer for user-owned OptMem logs.

This is an independent parser for the documented fixed-width data format. It
does not execute or depend on OptMem, whose repository currently has no
declared license.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..store import MemoryStore, normalize_timestamp

RECORD_BYTES = 320
RECORD_PATTERN = re.compile(r"^#(\d+) (\d{4}-\d{2}-\d{2}) (.+)$")


@dataclass(frozen=True, slots=True)
class OptMemImport:
    project: str
    source_path: str
    source_digest: str
    imported: int
    reused: int


@dataclass(frozen=True, slots=True)
class _ParsedRecord:
    original_id: int
    date: str
    content: str
    digest: str


def _parse_records(raw: bytes) -> list[_ParsedRecord]:
    """Validate the complete source before the importer changes the store."""
    if len(raw) % RECORD_BYTES:
        raise ValueError(
            f"OptMem log size {len(raw)} is not aligned to {RECORD_BYTES}-byte records"
        )

    records: list[_ParsedRecord] = []
    for offset in range(0, len(raw), RECORD_BYTES):
        record = raw[offset : offset + RECORD_BYTES]
        try:
            line = record.rstrip(b" \n").decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"invalid UTF-8 in OptMem record at byte {offset}") from exc
        match = RECORD_PATTERN.fullmatch(line)
        if not match:
            raise ValueError(f"invalid OptMem record at byte {offset}")
        original_id_text, date, content = match.groups()
        original_id = int(original_id_text)
        expected_id = offset // RECORD_BYTES
        if original_id != expected_id:
            raise ValueError(
                f"OptMem record id #{original_id} does not match physical position #{expected_id}"
            )
        try:
            normalize_timestamp(date)
        except ValueError as exc:
            raise ValueError(f"invalid OptMem date in record at byte {offset}: {date}") from exc
        records.append(
            _ParsedRecord(
                original_id=original_id,
                date=date,
                content=content,
                digest=hashlib.sha256(record).hexdigest(),
            )
        )
    return records


def _existing_records(
    store: MemoryStore,
    *,
    project: str,
    source_path: str,
) -> dict[int, list[tuple[str | None, str, str, dict[str, Any]]]]:
    """Index both current and pre-stable-URI imports of this exact source path."""
    existing: dict[int, list[tuple[str | None, str, str, dict[str, Any]]]] = {}
    for event in store.iter_events(project=project):
        if event.content is None:
            continue
        metadata = event.metadata
        if metadata.get("import") != "optmem" or metadata.get("source_log") != source_path:
            continue
        original_id = metadata.get("original_id")
        if not isinstance(original_id, int) or isinstance(original_id, bool):
            continue
        existing.setdefault(original_id, []).append(
            (event.source_uri, event.observed_at, event.content, metadata)
        )
    return existing


def _assert_unchanged(
    record: _ParsedRecord,
    imported: list[tuple[str | None, str, str, dict[str, Any]]],
    *,
    source_path: str,
) -> None:
    expected_observed_at = normalize_timestamp(record.date)
    for _source_uri, observed_at, content, metadata in imported:
        stored_digest = metadata.get("record_digest")
        if stored_digest is not None:
            unchanged = stored_digest == record.digest
        else:
            # Imports made before stable per-record digests can still be checked
            # from the immutable content and date kept in their event.
            unchanged = content == record.content and observed_at == expected_observed_at
        if not unchanged:
            raise ValueError(
                "OptMem source rewrite detected at "
                f"{source_path} record #{record.original_id}: an already imported "
                "physical record has different content or bytes"
            )


def import_optmem(
    store: MemoryStore,
    log_path: str | Path,
    *,
    project: str = "default",
) -> OptMemImport:
    project = project.strip()
    if not project:
        raise ValueError("project cannot be empty")
    path = Path(log_path).expanduser().resolve()
    raw = path.read_bytes()
    records = _parse_records(raw)
    digest = hashlib.sha256(raw).hexdigest()
    source_path = str(path)
    source_identity = hashlib.sha256(f"optmem-path-v1\0{source_path}".encode()).hexdigest()
    existing = _existing_records(store, project=project, source_path=source_path)

    # Conflict detection is deliberately a separate pass. A rewritten later
    # record must not leave earlier, previously unseen records partially added.
    for record in records:
        imported_versions = existing.get(record.original_id)
        if imported_versions:
            _assert_unchanged(record, imported_versions, source_path=source_path)

    imported = reused = 0
    for record in records:
        if record.original_id in existing:
            reused += 1
            continue
        source_uri = f"optmem://{source_identity}/{record.original_id}"
        store.append_event(
            record.content,
            project=project,
            kind="optmem_note",
            source_uri=source_uri,
            observed_at=f"{record.date}T00:00:00+00:00",
            metadata={
                "import": "optmem",
                "original_id": record.original_id,
                "record_digest": record.digest,
                "source_log": source_path,
                "source_digest": digest,
                "source_identity": source_identity,
            },
        )
        imported += 1
    return OptMemImport(project, source_path, digest, imported, reused)
