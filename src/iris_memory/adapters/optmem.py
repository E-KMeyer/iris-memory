"""One-way importer for user-owned OptMem logs.

This is an independent parser for the documented fixed-width data format. It
does not execute or depend on OptMem, whose repository currently has no
declared license.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..models import EventDraft
from ..store import MemoryStore, canonical_json, normalize_timestamp, sha256_text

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


@dataclass(frozen=True, slots=True)
class _LegacyRedaction:
    source_uri_hash: str
    content_hash: str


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


def _legacy_redactions(store: MemoryStore, *, project: str) -> tuple[_LegacyRedaction, ...]:
    """Return old redactions that predate explicit replay aliases."""

    with store._connect() as connection:
        rows = connection.execute(
            """
            SELECT target.source_uri_hash, target.content_hash, audit.metadata_json
            FROM redactions r
            JOIN events target ON target.id = r.target_event_id
            JOIN event_contents audit ON audit.event_id = r.audit_event_id
            WHERE target.project = ? AND target.kind = 'optmem_note'
            """,
            (project,),
        ).fetchall()
    legacy: list[_LegacyRedaction] = []
    for row in rows:
        metadata = json.loads(row["metadata_json"])
        if metadata.get("replay_source_uri_hashes"):
            continue
        legacy.append(
            _LegacyRedaction(
                source_uri_hash=row["source_uri_hash"],
                content_hash=row["content_hash"],
            )
        )
    return tuple(legacy)


def _redacted_records(
    store: MemoryStore,
    *,
    project: str,
    source_identity: str,
) -> dict[int, str]:
    """Return byte commitments retained by replay-safe OptMem redactions."""

    with store._connect() as connection:
        rows = connection.execute(
            """
            SELECT audit.metadata_json
            FROM redactions r
            JOIN events target ON target.id = r.target_event_id
            JOIN event_contents audit ON audit.event_id = r.audit_event_id
            WHERE target.project = ? AND target.kind = 'optmem_note'
            """,
            (project,),
        ).fetchall()

    records: dict[int, str] = {}
    for row in rows:
        metadata = json.loads(row["metadata_json"])
        replay_hashes = metadata.get("replay_source_uri_hashes")
        if replay_hashes is None:
            continue
        if metadata.get("replay_tombstone_version") == 1:
            raise ValueError(
                "OptMem replay tombstone v1 is ambiguous; refusing to import "
                "without a retained physical-record digest"
            )
        if metadata.get("replay_tombstone_version") != 2:
            raise ValueError("OptMem replay tombstone version is invalid")
        if not isinstance(replay_hashes, list) or not all(
            isinstance(value, str) for value in replay_hashes
        ):
            raise ValueError("OptMem replay tombstone hashes are invalid")

        committed_identity = metadata.get("optmem_source_identity_hash")
        original_id = metadata.get("optmem_record_ordinal")
        record_digest = metadata.get("optmem_record_digest")
        if (
            not isinstance(committed_identity, str)
            or len(committed_identity) != 64
            or any(character not in "0123456789abcdef" for character in committed_identity)
            or not isinstance(original_id, int)
            or isinstance(original_id, bool)
            or original_id < 0
            or not isinstance(record_digest, str)
            or len(record_digest) != 64
            or any(character not in "0123456789abcdef" for character in record_digest)
        ):
            raise ValueError("OptMem replay tombstone commitments are invalid")
        stable_uri = f"optmem://{committed_identity}/{original_id}"
        expected_hash = sha256_text(canonical_json(stable_uri))
        if expected_hash not in replay_hashes:
            raise ValueError("OptMem replay tombstone identity commitment is invalid")
        if committed_identity != source_identity:
            continue
        previous = records.setdefault(original_id, record_digest)
        if previous != record_digest:
            raise ValueError("OptMem replay tombstones contain conflicting record digests")
    return records


def _historical_prefix_digests(raw: bytes) -> tuple[str, ...]:
    digest = hashlib.sha256()
    prefixes: list[str] = []
    for offset in range(0, len(raw), RECORD_BYTES):
        digest.update(raw[offset : offset + RECORD_BYTES])
        prefixes.append(digest.hexdigest())
    return tuple(prefixes)


def _legacy_aliases(
    records: list[_ParsedRecord],
    *,
    raw: bytes,
    source_identity: str,
    known_source_digests: set[str],
    redactions: tuple[_LegacyRedaction, ...],
) -> dict[int, tuple[str, ...]]:
    """Resolve retired digest-based URIs without reviving erased payloads."""

    unresolved = {redaction.source_uri_hash for redaction in redactions}
    aliases: dict[int, set[str]] = {}
    for record in records:
        values = {
            f"optmem://{source_digest}/{record.original_id}"
            for source_digest in known_source_digests
        }
        if unresolved:
            stable_uri = f"optmem://{source_identity}/{record.original_id}"
            unresolved.discard(sha256_text(canonical_json(stable_uri)))
            for candidate in values:
                unresolved.discard(sha256_text(canonical_json(candidate)))
        aliases[record.original_id] = values

    # Old audits retained only the digest-based URI hash. Use matching content
    # as a bounded hint to reconstruct historical prefix identities; identity
    # is still confirmed by the URI hash, never by content alone.
    if unresolved:
        prefix_digests = _historical_prefix_digests(raw)
        records_by_content: dict[str, list[_ParsedRecord]] = {}
        for record in records:
            content_hash = hashlib.sha256(record.content.encode()).hexdigest()
            records_by_content.setdefault(content_hash, []).append(record)
        redactions_by_hash = {
            redaction.source_uri_hash: redaction for redaction in redactions
        }

        # One retired log digest was shared by every record in that import.
        # Discover it from one matching tombstone, then resolve the whole
        # historical generation in a single linear sweep.
        while unresolved:
            resolved_generation = False
            for source_hash in sorted(unresolved):
                redaction = redactions_by_hash[source_hash]
                for record in records_by_content.get(redaction.content_hash, ()):
                    for prefix_index in range(record.original_id, len(prefix_digests)):
                        source_digest = prefix_digests[prefix_index]
                        candidate = f"optmem://{source_digest}/{record.original_id}"
                        if sha256_text(canonical_json(candidate)) != source_hash:
                            continue
                        for generation_record in records[: prefix_index + 1]:
                            generation_alias = (
                                f"optmem://{source_digest}/"
                                f"{generation_record.original_id}"
                            )
                            generation_hash = sha256_text(
                                canonical_json(generation_alias)
                            )
                            if generation_hash in unresolved:
                                aliases[generation_record.original_id].add(
                                    generation_alias
                                )
                                unresolved.remove(generation_hash)
                        resolved_generation = True
                        break
                    if resolved_generation:
                        break
                if resolved_generation:
                    break
            if not resolved_generation:
                break

    if unresolved:
        raise ValueError(
            "OptMem import is ambiguous after a legacy redaction; refusing to "
            "risk replaying erased or rewritten source records"
        )
    return {
        original_id: tuple(sorted(values)) for original_id, values in aliases.items()
    }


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
    redacted = _redacted_records(
        store,
        project=project,
        source_identity=source_identity,
    )
    truncated_positions = sorted(
        original_id
        for original_id in existing.keys() | redacted.keys()
        if original_id >= len(records)
    )
    if truncated_positions:
        raise ValueError(
            "OptMem source truncation detected at "
            f"{source_path}: imported record #{truncated_positions[0]} is missing"
        )
    known_source_digests = {digest}
    for versions in existing.values():
        for source_uri, _observed_at, _content, metadata in versions:
            source_digest = metadata.get("source_digest")
            original_id = metadata.get("original_id")
            if (
                isinstance(source_digest, str)
                and isinstance(original_id, int)
                and not isinstance(original_id, bool)
                and source_uri == f"optmem://{source_digest}/{original_id}"
            ):
                known_source_digests.add(source_digest)
    legacy_aliases = _legacy_aliases(
        records,
        raw=raw,
        source_identity=source_identity,
        known_source_digests=known_source_digests,
        redactions=_legacy_redactions(store, project=project),
    )

    # Conflict detection is deliberately a separate pass. A rewritten later
    # record must not leave earlier, previously unseen records partially added.
    for record in records:
        imported_versions = existing.get(record.original_id)
        if imported_versions:
            _assert_unchanged(record, imported_versions, source_path=source_path)
        redacted_digest = redacted.get(record.original_id)
        if redacted_digest is not None and redacted_digest != record.digest:
            raise ValueError(
                "OptMem source rewrite detected at "
                f"{source_path} record #{record.original_id}: a redacted physical "
                "record has different bytes"
            )

    drafts: list[EventDraft] = []
    aliases: list[tuple[str, ...]] = []
    for record in records:
        source_uri = f"optmem://{source_identity}/{record.original_id}"
        if record.original_id in existing or record.original_id in redacted:
            continue
        drafts.append(
            EventDraft(
                content=record.content,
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
        )
        aliases.append(legacy_aliases[record.original_id])
    appended = store._append_events_deduplicated(
        drafts,
        source_uri_aliases=aliases,
    )
    return OptMemImport(
        project,
        source_path,
        digest,
        len(appended),
        len(records) - len(appended),
    )
