"""Transactional, local-first storage for Iris Memory."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any

from .models import Event, EventDraft, Fact, Redaction
from .schema import APPLICATION_ID, DDL, SCHEMA_FINGERPRINT, SCHEMA_VERSION


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def normalize_timestamp(value: str, *, end_of_day: bool = False) -> str:
    """Parse ISO-8601 input and emit one lexically sortable UTC representation."""

    text = value.strip()
    if not text:
        raise ValueError("timestamp cannot be empty")
    try:
        if len(text) == 10:
            parsed_date = date.fromisoformat(text)
            parsed = datetime.combine(
                parsed_date,
                time.max if end_of_day else time.min,
                tzinfo=timezone.utc,
            )
        else:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ValueError(f"invalid ISO-8601 timestamp: {value}") from exc
    return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _normalize_cached_timestamp(
    value: str,
    *,
    cache: dict[tuple[str, bool], str],
    end_of_day: bool = False,
) -> str:
    if not isinstance(value, str):
        raise ValueError("timestamps must be ISO-8601 text")
    key = (value, end_of_day)
    result = cache.get(key)
    if result is None:
        result = normalize_timestamp(value, end_of_day=end_of_day)
        cache[key] = result
    return result


def _event_payload(
    *,
    event_id: str,
    project: str,
    kind: str,
    content_hash: str,
    source_uri_hash: str,
    metadata_hash: str,
    observed_at: str,
    recorded_at: str,
    valid_from: str | None,
    valid_to: str | None,
    importance: float,
    hash_version: int = 2,
) -> str:
    return canonical_json(
        {
            "content_hash": content_hash,
            "id": event_id,
            "hash_version": hash_version,
            "importance": importance,
            "kind": kind,
            "metadata_hash": metadata_hash,
            "observed_at": observed_at,
            "project": project,
            "recorded_at": recorded_at,
            "source_uri_hash": source_uri_hash,
            "valid_from": valid_from,
            "valid_to": valid_to,
        }
    )


@dataclass(frozen=True, slots=True)
class _PreparedEvent:
    content: str
    project: str
    kind: str
    source_uri: str | None
    observed_at: str
    valid_from: str | None
    valid_to: str | None
    importance: float
    metadata_json: str
    content_hash: str
    source_uri_hash: str
    metadata_hash: str


class MemoryStore:
    """Owns one Iris Memory database and its rebuildable projections."""

    database_name = "iris.sqlite3"

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.database_path = self.root / self.database_name
        if not self.database_path.exists():
            raise FileNotFoundError(
                f"No Iris Memory store at {self.root}. Run `iris-memory init {self.root}`."
            )
        self._validate_database()

    @classmethod
    def create(cls, root: str | Path) -> MemoryStore:
        resolved = Path(root).expanduser().resolve()
        resolved.mkdir(parents=True, exist_ok=True)
        db_path = resolved / cls.database_name
        is_new = not db_path.exists() or db_path.stat().st_size == 0
        connection = sqlite3.connect(db_path)
        try:
            if not is_new:
                application_id = connection.execute("PRAGMA application_id").fetchone()[0]
                user_version = connection.execute("PRAGMA user_version").fetchone()[0]
                if application_id != APPLICATION_ID:
                    raise ValueError(f"not an Iris Memory database: {db_path}")
                if user_version != SCHEMA_VERSION:
                    raise ValueError(
                        f"unsupported Iris schema {user_version}; expected {SCHEMA_VERSION}"
                    )
                try:
                    fingerprint = connection.execute(
                        "SELECT value FROM schema_meta WHERE key = 'schema_fingerprint'"
                    ).fetchone()
                except sqlite3.DatabaseError as exc:
                    raise ValueError(
                        "Iris schema shape is incompatible; migration required"
                    ) from exc
                if fingerprint is None or fingerprint[0] != SCHEMA_FINGERPRINT:
                    raise ValueError("Iris schema shape is incompatible; migration required")
            connection.executescript(DDL)
            connection.execute(
                "INSERT OR IGNORE INTO schema_meta(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            connection.execute(
                "INSERT OR IGNORE INTO schema_meta(key, value) VALUES('schema_fingerprint', ?)",
                (SCHEMA_FINGERPRINT,),
            )
            connection.commit()
        finally:
            connection.close()
        return cls(resolved)

    def _validate_database(self) -> None:
        connection = sqlite3.connect(self.database_path)
        try:
            application_id = connection.execute("PRAGMA application_id").fetchone()[0]
            user_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if application_id != APPLICATION_ID:
                raise ValueError(f"not an Iris Memory database: {self.database_path}")
            if user_version != SCHEMA_VERSION:
                raise ValueError(
                    f"unsupported Iris schema {user_version}; expected {SCHEMA_VERSION}"
                )
            row = connection.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()
            if row is None or row[0] != str(SCHEMA_VERSION):
                raise ValueError("Iris schema metadata is missing or inconsistent")
            fingerprint = connection.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_fingerprint'"
            ).fetchone()
            if fingerprint is None or fingerprint[0] != SCHEMA_FINGERPRINT:
                raise ValueError("Iris schema shape is incompatible; migration required")
        except sqlite3.DatabaseError as exc:
            raise ValueError(f"invalid Iris Memory database: {self.database_path}") from exc
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA synchronous = FULL")
        return connection

    @staticmethod
    def _validated_ledger_state(
        connection: sqlite3.Connection,
    ) -> tuple[sqlite3.Row, int]:
        state = connection.execute(
            "SELECT event_count, head_hash FROM ledger_state WHERE id = 1"
        ).fetchone()
        if state is None:
            raise ValueError("ledger state is missing")
        shape = connection.execute(
            "SELECT count(*) AS count, coalesce(max(seq), 0) AS max_seq FROM events"
        ).fetchone()
        if shape["count"] != state["event_count"]:
            raise ValueError("ledger event count does not match its checkpoint")
        tail = connection.execute(
            "SELECT record_hash FROM events ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        expected_head = tail["record_hash"] if tail is not None else "0" * 64
        if state["head_hash"] != expected_head:
            raise ValueError("ledger head hash does not match its tail")
        return state, shape["max_seq"]

    @staticmethod
    def _append_event_in_connection(
        connection: sqlite3.Connection,
        *,
        content: str,
        project: str,
        kind: str,
        source_uri: str | None,
        observed_at: str,
        valid_from: str | None,
        valid_to: str | None,
        importance: float,
        metadata_json: str,
    ) -> sqlite3.Row:
        recorded_at = utc_now()
        event_id = f"evt_{uuid.uuid4().hex}"
        content_hash = sha256_text(content)
        source_uri_hash = sha256_text(canonical_json(source_uri))
        metadata_hash = sha256_text(metadata_json)
        state, _previous_max_seq = MemoryStore._validated_ledger_state(connection)
        prev_hash = state["head_hash"]
        payload = _event_payload(
            event_id=event_id,
            project=project,
            kind=kind,
            content_hash=content_hash,
            source_uri_hash=source_uri_hash,
            metadata_hash=metadata_hash,
            observed_at=observed_at,
            recorded_at=recorded_at,
            valid_from=valid_from,
            valid_to=valid_to,
            importance=importance,
        )
        record_hash = sha256_text("iris-event-v2\x00" + prev_hash + "\x00" + payload)
        cursor = connection.execute(
            """
            INSERT INTO events(
                id, project, kind, content_hash, source_uri_hash, metadata_hash,
                observed_at, recorded_at, valid_from, valid_to, importance,
                hash_version, prev_hash, record_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 2, ?, ?)
            """,
            (
                event_id,
                project,
                kind,
                content_hash,
                source_uri_hash,
                metadata_hash,
                observed_at,
                recorded_at,
                valid_from,
                valid_to,
                importance,
                prev_hash,
                record_hash,
            ),
        )
        connection.execute(
            """
            INSERT INTO event_contents(event_id, content, source_uri, metadata_json)
            VALUES (?, ?, ?, ?)
            """,
            (event_id, content, source_uri, metadata_json),
        )
        MemoryStore._insert_document(
            connection,
            doc_type="event",
            doc_id=event_id,
            project=project,
            text=content,
        )
        connection.execute(
            "UPDATE ledger_state SET event_count = event_count + 1, head_hash = ? WHERE id = 1",
            (record_hash,),
        )
        row = connection.execute(
            """
            SELECT e.*, c.content, c.source_uri, c.metadata_json, 0 AS redacted
            FROM events e JOIN event_contents c ON c.event_id = e.id
            WHERE e.seq = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()
        if row is None:
            raise RuntimeError("event insert did not return a row")
        return row

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> Event:
        return Event(
            seq=row["seq"],
            id=row["id"],
            project=row["project"],
            kind=row["kind"],
            content=row["content"],
            content_hash=row["content_hash"],
            source_uri=row["source_uri"],
            observed_at=row["observed_at"],
            recorded_at=row["recorded_at"],
            valid_from=row["valid_from"],
            valid_to=row["valid_to"],
            importance=row["importance"],
            metadata=(
                json.loads(row["metadata_json"]) if row["metadata_json"] is not None else {}
            ),
            prev_hash=row["prev_hash"],
            record_hash=row["record_hash"],
            redacted=bool(row["redacted"]),
        )

    @staticmethod
    def _row_to_fact(row: sqlite3.Row) -> Fact:
        return Fact(
            id=row["id"],
            project=row["project"],
            subject=row["subject"],
            predicate=row["predicate"],
            object=row["object"],
            valid_from=row["valid_from"],
            valid_to=row["valid_to"],
            recorded_at=row["recorded_at"],
            confidence=row["confidence"],
            status=row["status"],
            source_event_id=row["source_event_id"],
            supersedes_fact_id=row["supersedes_fact_id"],
        )

    @staticmethod
    def _index_document(
        connection: sqlite3.Connection,
        *,
        doc_type: str,
        doc_id: str,
        project: str,
        text: str,
    ) -> None:
        connection.execute(
            "DELETE FROM search_fts WHERE doc_type = ? AND doc_id = ? AND project = ?",
            (doc_type, doc_id, project),
        )
        connection.execute(
            "INSERT INTO search_fts(doc_type, doc_id, project, text) VALUES (?, ?, ?, ?)",
            (doc_type, doc_id, project, text),
        )

    @staticmethod
    def _insert_document(
        connection: sqlite3.Connection,
        *,
        doc_type: str,
        doc_id: str,
        project: str,
        text: str,
    ) -> None:
        """Index a document whose identity is guaranteed to be new."""

        connection.execute(
            "INSERT INTO search_fts(doc_type, doc_id, project, text) VALUES (?, ?, ?, ?)",
            (doc_type, doc_id, project, text),
        )

    @staticmethod
    def _prepare_event(
        draft: EventDraft,
        *,
        default_observed_at: str,
        timestamp_cache: dict[tuple[str, bool], str],
    ) -> _PreparedEvent:
        if not isinstance(draft, EventDraft):
            raise ValueError("batch items must be EventDraft values")
        if not isinstance(draft.content, str):
            raise ValueError("event content must be text")
        if not isinstance(draft.project, str) or not isinstance(draft.kind, str):
            raise ValueError("project and kind must be text")
        if draft.source_uri is not None and not isinstance(draft.source_uri, str):
            raise ValueError("source_uri must be text or null")
        if not draft.content.strip():
            raise ValueError("event content cannot be empty")

        project = draft.project.strip()
        kind = draft.kind.strip()
        if not project or not kind:
            raise ValueError("project and kind cannot be empty")
        if (
            isinstance(draft.importance, bool)
            or not isinstance(draft.importance, (int, float))
            or not 0.0 <= draft.importance <= 1.0
        ):
            raise ValueError("importance must be between 0 and 1")
        importance = float(draft.importance)

        observed_source = draft.observed_at or default_observed_at
        observed_at = _normalize_cached_timestamp(observed_source, cache=timestamp_cache)
        valid_from = (
            _normalize_cached_timestamp(draft.valid_from, cache=timestamp_cache)
            if draft.valid_from
            else None
        )
        valid_to = (
            _normalize_cached_timestamp(draft.valid_to, cache=timestamp_cache)
            if draft.valid_to
            else None
        )
        effective_start = valid_from or observed_at
        if valid_to is not None and valid_to <= effective_start:
            raise ValueError("valid_to must be later than valid_from/observed_at")

        metadata = draft.metadata if draft.metadata is not None else {}
        if not isinstance(metadata, Mapping):
            raise ValueError("event metadata must be a JSON object")
        try:
            metadata_json = "{}" if not metadata else canonical_json(dict(metadata))
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError("event metadata must be JSON serializable") from exc

        return _PreparedEvent(
            content=draft.content,
            project=project,
            kind=kind,
            source_uri=draft.source_uri,
            observed_at=observed_at,
            valid_from=valid_from,
            valid_to=valid_to,
            importance=importance,
            metadata_json=metadata_json,
            content_hash=sha256_text(draft.content),
            source_uri_hash=sha256_text(canonical_json(draft.source_uri)),
            metadata_hash=sha256_text(metadata_json),
        )

    def _append_events(
        self,
        drafts: Iterable[EventDraft],
        *,
        source_uri_aliases: Iterable[Iterable[str]] | None = None,
    ) -> tuple[Event, ...]:
        default_observed_at = utc_now()
        timestamp_cache: dict[tuple[str, bool], str] = {}
        prepared = tuple(
            self._prepare_event(
                draft,
                default_observed_at=default_observed_at,
                timestamp_cache=timestamp_cache,
            )
            for draft in drafts
        )
        if not prepared:
            if source_uri_aliases is not None and tuple(source_uri_aliases):
                raise ValueError("source URI aliases must match the batch length")
            return ()

        alias_hashes: tuple[frozenset[str], ...] | None = None
        if source_uri_aliases is not None:
            aliases = tuple(tuple(values) for values in source_uri_aliases)
            if len(aliases) != len(prepared):
                raise ValueError("source URI aliases must match the batch length")
            hashed: list[frozenset[str]] = []
            for item, values in zip(prepared, aliases, strict=True):
                if item.source_uri is None:
                    raise ValueError("deduplicated events require a source URI")
                candidates = {item.source_uri_hash}
                for value in values:
                    if not isinstance(value, str) or not value.strip():
                        raise ValueError("source URI aliases must be non-empty text")
                    candidates.add(sha256_text(canonical_json(value)))
                hashed.append(frozenset(candidates))
            alias_hashes = tuple(hashed)

        with self._write() as connection:
            state, previous_max_seq = self._validated_ledger_state(connection)

            if alias_hashes is not None:
                prepared, alias_hashes = self._filter_replayed_sources(
                    connection, prepared, alias_hashes
                )
                if not prepared:
                    return ()

            recorded_at = utc_now()
            prev_hash = state["head_hash"]
            id_base = uuid.uuid4().int
            event_rows: list[tuple[Any, ...]] = []
            content_rows: list[tuple[Any, ...]] = []
            search_rows: list[tuple[str, str, str, str]] = []

            for index, item in enumerate(prepared):
                event_id = f"evt_{(id_base + index) % (1 << 128):032x}"
                payload = _event_payload(
                    event_id=event_id,
                    project=item.project,
                    kind=item.kind,
                    content_hash=item.content_hash,
                    source_uri_hash=item.source_uri_hash,
                    metadata_hash=item.metadata_hash,
                    observed_at=item.observed_at,
                    recorded_at=recorded_at,
                    valid_from=item.valid_from,
                    valid_to=item.valid_to,
                    importance=item.importance,
                )
                record_hash = sha256_text(
                    "iris-event-v2\x00" + prev_hash + "\x00" + payload
                )
                event_rows.append(
                    (
                        event_id,
                        item.project,
                        item.kind,
                        item.content_hash,
                        item.source_uri_hash,
                        item.metadata_hash,
                        item.observed_at,
                        recorded_at,
                        item.valid_from,
                        item.valid_to,
                        item.importance,
                        prev_hash,
                        record_hash,
                    )
                )
                content_rows.append(
                    (event_id, item.content, item.source_uri, item.metadata_json)
                )
                search_rows.append(("event", event_id, item.project, item.content))
                prev_hash = record_hash

            connection.executemany(
                """
                INSERT INTO events(
                    id, project, kind, content_hash, source_uri_hash, metadata_hash,
                    observed_at, recorded_at, valid_from, valid_to, importance,
                    hash_version, prev_hash, record_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 2, ?, ?)
                """,
                event_rows,
            )
            connection.executemany(
                """
                INSERT INTO event_contents(event_id, content, source_uri, metadata_json)
                VALUES (?, ?, ?, ?)
                """,
                content_rows,
            )
            connection.executemany(
                "INSERT INTO search_fts(doc_type, doc_id, project, text) VALUES (?, ?, ?, ?)",
                search_rows,
            )
            checkpoint = connection.execute(
                """
                UPDATE ledger_state
                SET event_count = ?, head_hash = ?
                WHERE id = 1 AND event_count = ? AND head_hash = ?
                """,
                (
                    state["event_count"] + len(prepared),
                    prev_hash,
                    state["event_count"],
                    state["head_hash"],
                ),
            )
            if checkpoint.rowcount != 1:
                raise RuntimeError("ledger checkpoint changed during batch append")
            rows = connection.execute(
                """
                SELECT e.*, c.content, c.source_uri, c.metadata_json, 0 AS redacted
                FROM events e JOIN event_contents c ON c.event_id = e.id
                WHERE e.seq > ? ORDER BY e.seq
                """,
                (previous_max_seq,),
            ).fetchall()
            if len(rows) != len(prepared):
                raise RuntimeError("batch append returned an unexpected event range")
        return tuple(self._row_to_event(row) for row in rows)

    @staticmethod
    def _filter_replayed_sources(
        connection: sqlite3.Connection,
        prepared: tuple[_PreparedEvent, ...],
        alias_hashes: tuple[frozenset[str], ...],
    ) -> tuple[tuple[_PreparedEvent, ...], tuple[frozenset[str], ...]]:
        """Drop identical source replays and reject conflicting ones under the writer lock."""

        hashes_by_project: dict[str, set[str]] = {}
        for item, hashes in zip(prepared, alias_hashes, strict=True):
            hashes_by_project.setdefault(item.project, set()).update(hashes)

        existing: dict[tuple[str, str], list[sqlite3.Row]] = {}
        for project, hashes in hashes_by_project.items():
            ordered_hashes = sorted(hashes)
            for start in range(0, len(ordered_hashes), 900):
                chunk = ordered_hashes[start : start + 900]
                placeholders = ",".join("?" for _ in chunk)
                rows = connection.execute(
                    f"""
                    SELECT id, project, kind, content_hash, source_uri_hash,
                           observed_at, valid_from, valid_to, importance
                    FROM events
                    WHERE project = ? AND source_uri_hash IN ({placeholders})
                    """,  # noqa: S608 - placeholders are generated, values stay bound
                    (project, *chunk),
                )
                for row in rows:
                    existing.setdefault(
                        (row["project"], row["source_uri_hash"]), []
                    ).append(row)

        # Redaction audits can retain non-sensitive replay aliases. This makes
        # a legacy source identity behave as a tombstone after its payload is erased.
        projects = sorted(hashes_by_project)
        project_placeholders = ",".join("?" for _ in projects)
        tombstones = connection.execute(
            f"""
            SELECT target.id, target.project, target.kind, target.content_hash,
                   target.source_uri_hash, target.observed_at, target.valid_from,
                   target.valid_to, target.importance, audit.metadata_json
            FROM redactions r
            JOIN events target ON target.id = r.target_event_id
            JOIN event_contents audit ON audit.event_id = r.audit_event_id
            WHERE target.project IN ({project_placeholders})
            """,  # noqa: S608 - placeholders are generated, values stay bound
            projects,
        )
        for row in tombstones:
            try:
                metadata = json.loads(row["metadata_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise ValueError("redaction replay tombstone metadata is invalid") from exc
            replay_hashes = metadata.get("replay_source_uri_hashes", [])
            if not isinstance(replay_hashes, list) or not all(
                isinstance(value, str) for value in replay_hashes
            ):
                raise ValueError("redaction replay tombstone hashes are invalid")
            for source_hash in replay_hashes:
                if source_hash in hashes_by_project[row["project"]]:
                    existing.setdefault((row["project"], source_hash), []).append(row)

        def same_immutable_source(item: _PreparedEvent, other: Any) -> bool:
            return (
                item.kind == other["kind"]
                and item.content_hash == other["content_hash"]
                and item.observed_at == other["observed_at"]
                and item.valid_from == other["valid_from"]
                and item.valid_to == other["valid_to"]
                and item.importance == other["importance"]
            )

        accepted: list[_PreparedEvent] = []
        accepted_hashes: list[frozenset[str]] = []
        batch_sources: dict[tuple[str, str], _PreparedEvent] = {}
        for item, hashes in zip(prepared, alias_hashes, strict=True):
            matches = {
                row["id"]: row
                for source_hash in hashes
                for row in existing.get((item.project, source_hash), ())
            }
            if matches:
                if not all(same_immutable_source(item, row) for row in matches.values()):
                    raise ValueError(
                        "source replay conflicts with immutable event content or timing"
                    )
                continue

            prior = next(
                (
                    batch_sources[(item.project, source_hash)]
                    for source_hash in hashes
                    if (item.project, source_hash) in batch_sources
                ),
                None,
            )
            if prior is not None:
                if not same_immutable_source(
                    item,
                    {
                        "kind": prior.kind,
                        "content_hash": prior.content_hash,
                        "observed_at": prior.observed_at,
                        "valid_from": prior.valid_from,
                        "valid_to": prior.valid_to,
                        "importance": prior.importance,
                    },
                ):
                    raise ValueError("batch contains conflicting source replays")
                continue

            accepted.append(item)
            accepted_hashes.append(hashes)
            for source_hash in hashes:
                batch_sources[(item.project, source_hash)] = item

        return tuple(accepted), tuple(accepted_hashes)

    def append_events(self, drafts: Iterable[EventDraft]) -> tuple[Event, ...]:
        """Append a complete batch in order with one durable, atomic commit.

        All inputs are validated before the writer lock is acquired. Success
        acknowledges the whole batch; any validation, ledger, index, or commit
        failure leaves none of its events visible.
        """

        return self._append_events(drafts)

    def _append_events_deduplicated(
        self,
        drafts: Iterable[EventDraft],
        *,
        source_uri_aliases: Iterable[Iterable[str]],
    ) -> tuple[Event, ...]:
        """Append import drafts once per immutable source identity."""

        return self._append_events(drafts, source_uri_aliases=source_uri_aliases)

    def append_event(
        self,
        content: str,
        *,
        project: str = "default",
        kind: str = "note",
        source_uri: str | None = None,
        observed_at: str | None = None,
        valid_from: str | None = None,
        valid_to: str | None = None,
        importance: float = 0.5,
        metadata: dict[str, Any] | None = None,
    ) -> Event:
        return self.append_events(
            (
                EventDraft(
                    content=content,
                    project=project,
                    kind=kind,
                    source_uri=source_uri,
                    observed_at=observed_at,
                    valid_from=valid_from,
                    valid_to=valid_to,
                    importance=importance,
                    metadata=metadata,
                ),
            )
        )[0]

    def get_event(self, event_id: str) -> Event | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT e.*, c.content, c.source_uri, c.metadata_json,
                       c.event_id IS NULL AS redacted
                FROM events e LEFT JOIN event_contents c ON c.event_id = e.id
                WHERE e.id = ?
                """,
                (event_id,),
            ).fetchone()
        return self._row_to_event(row) if row else None

    def iter_events(
        self,
        *,
        project: str | None = None,
        start_seq: int | None = None,
        end_seq: int | None = None,
    ) -> Iterator[Event]:
        clauses: list[str] = []
        params: list[Any] = []
        if project is not None:
            clauses.append("project = ?")
            params.append(project)
        if start_seq is not None:
            clauses.append("seq >= ?")
            params.append(start_seq)
        if end_seq is not None:
            clauses.append("seq <= ?")
            params.append(end_seq)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        connection = self._connect()
        try:
            cursor = connection.execute(
                """
                SELECT e.*, c.content, c.source_uri, c.metadata_json,
                       c.event_id IS NULL AS redacted
                FROM events e LEFT JOIN event_contents c ON c.event_id = e.id
                """
                + where.replace("project", "e.project")
                + " ORDER BY e.seq",
                params,
            )
            for row in cursor:
                yield self._row_to_event(row)
        finally:
            connection.close()

    def add_fact(
        self,
        subject: str,
        predicate: str,
        object_: str,
        *,
        project: str = "default",
        source_event_id: str | None = None,
        source_uri: str | None = None,
        valid_from: str | None = None,
        confidence: float = 1.0,
        supersede: bool = True,
    ) -> Fact:
        subject, predicate, object_ = subject.strip(), predicate.strip(), object_.strip()
        project = project.strip()
        if not subject or not predicate or not object_ or not project:
            raise ValueError("subject, predicate, object and project cannot be empty")
        if not 0.0 <= confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")

        valid_from = normalize_timestamp(valid_from or utc_now())

        recorded_at = utc_now()
        fact_id = f"fact_{uuid.uuid4().hex}"
        superseded_id: str | None = None
        with self._write() as connection:
            if source_event_id is not None:
                event_row = connection.execute(
                    """
                    SELECT e.project
                    FROM events e JOIN event_contents c ON c.event_id = e.id
                    WHERE e.id = ?
                    """,
                    (source_event_id,),
                ).fetchone()
                if event_row is None:
                    raise ValueError(
                        f"source event does not exist or was redacted: {source_event_id}"
                    )
                if event_row["project"] != project:
                    raise ValueError("source event belongs to a different project")
            current = connection.execute(
                """
                SELECT * FROM facts
                WHERE project = ? AND subject = ? AND predicate = ? AND status = 'current'
                ORDER BY valid_from DESC LIMIT 1
                """,
                (project, subject, predicate),
            ).fetchone()
            if current and current["object"] == object_:
                corroborating_event_id = source_event_id
                if corroborating_event_id is None and source_uri:
                    evidence_row = self._append_event_in_connection(
                        connection,
                        content=f"{subject} — {predicate} → {object_}",
                        project=project,
                        kind="fact_evidence",
                        source_uri=source_uri,
                        observed_at=utc_now(),
                        valid_from=valid_from,
                        valid_to=None,
                        importance=max(0.7, confidence),
                        metadata_json=canonical_json(
                            {
                                "subject": subject,
                                "predicate": predicate,
                                "object": object_,
                                "confidence": confidence,
                                "corroborates_fact_id": current["id"],
                            }
                        ),
                    )
                    corroborating_event_id = evidence_row["id"]
                    connection.execute(
                        "DELETE FROM search_fts WHERE doc_type = 'event' AND doc_id = ?",
                        (corroborating_event_id,),
                    )
                if corroborating_event_id is not None:
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO fact_evidence_links(
                            fact_id, event_id, confidence, linked_at
                        ) VALUES (?, ?, ?, ?)
                        """,
                        (current["id"], corroborating_event_id, confidence, utc_now()),
                    )
                return self._row_to_fact(current)
            if current and supersede and valid_from <= current["valid_from"]:
                raise ValueError("a superseding fact must start after the current fact")
            if source_event_id is None:
                event_row = self._append_event_in_connection(
                    connection,
                    content=f"{subject} — {predicate} → {object_}",
                    project=project,
                    kind="fact_evidence",
                    source_uri=source_uri,
                    observed_at=utc_now(),
                    valid_from=valid_from,
                    valid_to=None,
                    importance=max(0.7, confidence),
                    metadata_json=canonical_json(
                        {
                            "subject": subject,
                            "predicate": predicate,
                            "object": object_,
                            "confidence": confidence,
                        }
                    ),
                )
                source_event_id = event_row["id"]
                # The temporal fact projection is the queryable claim. Keeping
                # its auto-generated evidence event in FTS would surface stale
                # superseded values as if they were current facts.
                connection.execute(
                    "DELETE FROM search_fts WHERE doc_type = 'event' AND doc_id = ?",
                    (source_event_id,),
                )
            if current and supersede:
                superseded_id = current["id"]
                connection.execute(
                    "UPDATE facts SET status = 'superseded', valid_to = ? WHERE id = ?",
                    (valid_from, superseded_id),
                )
            connection.execute(
                """
                INSERT INTO facts(
                    id, project, subject, predicate, object, valid_from, valid_to,
                    recorded_at, confidence, status, source_event_id, supersedes_fact_id
                ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)
                """,
                (
                    fact_id,
                    project,
                    subject,
                    predicate,
                    object_,
                    valid_from,
                    recorded_at,
                    confidence,
                    "contested" if current and not supersede else "current",
                    source_event_id,
                    superseded_id,
                ),
            )
            connection.execute(
                """
                INSERT INTO fact_evidence_links(fact_id, event_id, confidence, linked_at)
                VALUES (?, ?, ?, ?)
                """,
                (fact_id, source_event_id, confidence, utc_now()),
            )
            self._index_document(
                connection,
                doc_type="fact",
                doc_id=fact_id,
                project=project,
                text=f"{subject} {predicate} {object_}",
            )
            row = connection.execute("SELECT * FROM facts WHERE id = ?", (fact_id,)).fetchone()
        return self._row_to_fact(row)

    def redact_event(self, event_id: str, *, reason: str) -> Redaction:
        """Erase one event payload and invalidate projections without rewriting history."""

        event_id = event_id.strip()
        reason = reason.strip()
        if not event_id:
            raise ValueError("event id cannot be empty")
        if not reason:
            raise ValueError("redaction reason cannot be empty")

        with self._write() as connection:
            target = connection.execute(
                """
                SELECT e.*, c.content, c.source_uri, c.metadata_json
                FROM events e LEFT JOIN event_contents c ON c.event_id = e.id
                WHERE e.id = ?
                """,
                (event_id,),
            ).fetchone()
            if target is None:
                raise ValueError(f"event does not exist: {event_id}")
            if target["kind"] == "redaction_audit":
                raise ValueError("redaction audit events cannot be redacted")
            if target["content"] is None:
                raise ValueError(f"event was already redacted: {event_id}")

            redacted_at = utc_now()
            target_metadata = json.loads(target["metadata_json"])
            replay_source_uri_hashes: set[str] = set()

            # Migrate the retired OptMem URI scheme while its private metadata
            # is still present. Only the stable SHA-256 identity survives.
            original_id = (
                target_metadata.get("original_id")
                if isinstance(target_metadata, dict)
                else None
            )
            source_log = (
                target_metadata.get("source_log")
                if isinstance(target_metadata, dict)
                else None
            )
            if (
                isinstance(target_metadata, dict)
                and target_metadata.get("import") == "optmem"
                and isinstance(source_log, str)
                and isinstance(original_id, int)
                and not isinstance(original_id, bool)
            ):
                source_identity = hashlib.sha256(
                    f"optmem-path-v1\0{source_log}".encode()
                ).hexdigest()
                stable_uri = f"optmem://{source_identity}/{original_id}"
                replay_source_uri_hashes.add(sha256_text(canonical_json(stable_uri)))

            audit_values: dict[str, Any] = {
                "target_event_id": event_id,
                "target_content_hash": target["content_hash"],
                "target_source_uri_hash": target["source_uri_hash"],
                "target_metadata_hash": target["metadata_hash"],
                "reason": reason,
            }
            if replay_source_uri_hashes:
                audit_values["replay_source_uri_hashes"] = sorted(
                    replay_source_uri_hashes
                )
                record_digest = target_metadata.get("record_digest")
                if (
                    isinstance(record_digest, str)
                    and len(record_digest) == 64
                    and all(character in "0123456789abcdef" for character in record_digest)
                ):
                    audit_values["replay_tombstone_version"] = 2
                    audit_values["optmem_source_identity_hash"] = source_identity
                    audit_values["optmem_record_ordinal"] = original_id
                    audit_values["optmem_record_digest"] = record_digest
                else:
                    # V1 prevents payload resurrection, but cannot prove that a
                    # later physical record still has the same bytes.
                    audit_values["replay_tombstone_version"] = 1
            audit_metadata = canonical_json(audit_values)
            audit = self._append_event_in_connection(
                connection,
                content=f"Payload redacted for event {event_id}",
                project=target["project"],
                kind="redaction_audit",
                source_uri=None,
                observed_at=redacted_at,
                valid_from=redacted_at,
                valid_to=None,
                importance=1.0,
                metadata_json=audit_metadata,
            )
            connection.execute(
                "DELETE FROM search_fts WHERE doc_type = 'event' AND doc_id = ?",
                (audit["id"],),
            )
            connection.execute(
                """
                INSERT INTO redactions(
                    target_event_id, audit_event_id, content_hash,
                    source_uri_hash, metadata_hash, redacted_at, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    audit["id"],
                    target["content_hash"],
                    target["source_uri_hash"],
                    target["metadata_hash"],
                    redacted_at,
                    reason,
                ),
            )

            affected_facts = [
                row["id"]
                for row in connection.execute(
                    "SELECT id FROM facts WHERE source_event_id = ?", (event_id,)
                )
            ]
            if affected_facts:
                placeholders = ",".join("?" for _ in affected_facts)
                connection.execute(
                    f"UPDATE facts SET supersedes_fact_id = NULL "
                    f"WHERE supersedes_fact_id IN ({placeholders})",  # noqa: S608
                    affected_facts,
                )
                connection.execute(
                    f"DELETE FROM fact_evidence_links WHERE fact_id IN ({placeholders})",  # noqa: S608
                    affected_facts,
                )
                connection.execute(
                    f"DELETE FROM search_fts WHERE doc_type = 'fact' "
                    f"AND doc_id IN ({placeholders})",  # noqa: S608
                    affected_facts,
                )
                connection.execute(
                    f"DELETE FROM facts WHERE id IN ({placeholders})",  # noqa: S608
                    affected_facts,
                )
            connection.execute(
                "DELETE FROM fact_evidence_links WHERE event_id = ?", (event_id,)
            )
            connection.execute(
                "DELETE FROM search_fts WHERE doc_type = 'event' AND doc_id = ?", (event_id,)
            )
            connection.execute(
                "DELETE FROM search_fts WHERE doc_type = 'summary' AND project = ?",
                (target["project"],),
            )
            connection.execute("DELETE FROM summaries WHERE project = ?", (target["project"],))
            connection.execute(
                "DELETE FROM summary_state WHERE project = ?", (target["project"],)
            )
            connection.execute("DELETE FROM event_contents WHERE event_id = ?", (event_id,))

        return Redaction(
            target_event_id=event_id,
            audit_event_id=audit["id"],
            content_hash=target["content_hash"],
            source_uri_hash=target["source_uri_hash"],
            metadata_hash=target["metadata_hash"],
            redacted_at=redacted_at,
            reason=reason,
        )

    def verify_chain(self) -> tuple[bool, list[str]]:
        errors: list[str] = []
        expected_prev = "0" * 64
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT e.*, c.content, c.source_uri, c.metadata_json,
                       c.event_id IS NULL AS redacted
                FROM events e LEFT JOIN event_contents c ON c.event_id = e.id
                ORDER BY e.seq
                """
            )
            for row in rows:
                if row["prev_hash"] != expected_prev:
                    errors.append(f"event {row['id']} has a broken previous-hash link")
                content_hash = sha256_text(row["content"]) if row["content"] is not None else None
                if content_hash is not None and content_hash != row["content_hash"]:
                    errors.append(f"event {row['id']} content hash does not match")
                if row["content"] is not None:
                    source_uri_hash = sha256_text(canonical_json(row["source_uri"]))
                    metadata_hash = sha256_text(row["metadata_json"])
                    if source_uri_hash != row["source_uri_hash"]:
                        errors.append(f"event {row['id']} source URI hash does not match")
                    if metadata_hash != row["metadata_hash"]:
                        errors.append(f"event {row['id']} metadata hash does not match")
                    try:
                        parsed_metadata = json.loads(row["metadata_json"])
                        if not isinstance(parsed_metadata, dict):
                            raise ValueError("metadata must be an object")
                    except (TypeError, ValueError, json.JSONDecodeError) as exc:
                        errors.append(f"event {row['id']} cannot be verified: {exc}")
                if row["hash_version"] != 2:
                    errors.append(f"event {row['id']} has unsupported hash version")
                try:
                    payload = _event_payload(
                        event_id=row["id"],
                        project=row["project"],
                        kind=row["kind"],
                        content_hash=row["content_hash"],
                        source_uri_hash=row["source_uri_hash"],
                        metadata_hash=row["metadata_hash"],
                        observed_at=row["observed_at"],
                        recorded_at=row["recorded_at"],
                        valid_from=row["valid_from"],
                        valid_to=row["valid_to"],
                        importance=row["importance"],
                        hash_version=row["hash_version"],
                    )
                    calculated = sha256_text(
                        "iris-event-v2\x00" + row["prev_hash"] + "\x00" + payload
                    )
                    if calculated != row["record_hash"]:
                        errors.append(f"event {row['id']} record hash does not match")
                except (TypeError, ValueError, json.JSONDecodeError) as exc:
                    errors.append(f"event {row['id']} cannot be verified: {exc}")
                expected_prev = row["record_hash"]
                if row["content"] is None:
                    redaction = connection.execute(
                        """
                        SELECT r.*, a.kind AS audit_kind, a.seq AS audit_seq,
                               ac.metadata_json AS audit_metadata,
                               c.event_id IS NOT NULL AS audit_content_present
                        FROM redactions r
                        JOIN events a ON a.id = r.audit_event_id
                        JOIN event_contents ac ON ac.event_id = a.id
                        LEFT JOIN event_contents c ON c.event_id = a.id
                        WHERE r.target_event_id = ?
                        """,
                        (row["id"],),
                    ).fetchone()
                    if redaction is None:
                        errors.append(f"event {row['id']} payload is missing without a redaction")
                    else:
                        try:
                            audit_metadata = json.loads(redaction["audit_metadata"])
                        except (TypeError, json.JSONDecodeError):
                            audit_metadata = {}
                        if redaction["content_hash"] != row["content_hash"]:
                            errors.append(f"event {row['id']} redaction hash does not match")
                        if redaction["source_uri_hash"] != row["source_uri_hash"]:
                            errors.append(f"event {row['id']} redaction source hash does not match")
                        if redaction["metadata_hash"] != row["metadata_hash"]:
                            errors.append(
                                f"event {row['id']} redaction metadata hash does not match"
                            )
                        if redaction["audit_kind"] != "redaction_audit":
                            errors.append(f"event {row['id']} redaction audit has the wrong kind")
                        if redaction["audit_seq"] <= row["seq"]:
                            errors.append(f"event {row['id']} redaction audit precedes its target")
                        if not redaction["audit_content_present"]:
                            errors.append(f"event {row['id']} redaction audit payload is missing")
                        if (
                            audit_metadata.get("target_event_id") != row["id"]
                            or audit_metadata.get("target_content_hash") != row["content_hash"]
                            or audit_metadata.get("target_source_uri_hash")
                            != row["source_uri_hash"]
                            or audit_metadata.get("target_metadata_hash") != row["metadata_hash"]
                            or audit_metadata.get("reason") != redaction["reason"]
                        ):
                            errors.append(
                                f"event {row['id']} redaction audit metadata does not match"
                            )
            state = connection.execute(
                "SELECT event_count, head_hash FROM ledger_state WHERE id = 1"
            ).fetchone()
            if state is None:
                errors.append("ledger state is missing")
            else:
                actual_count = connection.execute("SELECT count(*) FROM events").fetchone()[0]
                if state["event_count"] != actual_count:
                    errors.append("ledger checkpoint event count does not match")
                if state["head_hash"] != expected_prev:
                    errors.append("ledger checkpoint head hash does not match")
        return not errors, errors

    def stats(self, *, project: str | None = None) -> dict[str, Any]:
        clause = " WHERE project = ?" if project else ""
        params = (project,) if project else ()
        with self._connect() as connection:
            counts = {
                table: connection.execute(
                    f"SELECT count(*) FROM {table}" + clause,
                    params,  # noqa: S608
                ).fetchone()[0]
                for table in (
                    "events",
                    "facts",
                    "graph_nodes",
                    "graph_edges",
                    "summaries",
                )
            }
            if project:
                counts["event_contents"] = connection.execute(
                    """
                    SELECT count(*)
                    FROM event_contents c JOIN events e ON e.id = c.event_id
                    WHERE e.project = ?
                    """,
                    params,
                ).fetchone()[0]
                counts["redactions"] = connection.execute(
                    """
                    SELECT count(*)
                    FROM redactions r JOIN events e ON e.id = r.target_event_id
                    WHERE e.project = ?
                    """,
                    params,
                ).fetchone()[0]
            else:
                counts["event_contents"] = connection.execute(
                    "SELECT count(*) FROM event_contents"
                ).fetchone()[0]
                counts["redactions"] = connection.execute(
                    "SELECT count(*) FROM redactions"
                ).fetchone()[0]
            current_fact_scope = (
                " WHERE project = ? AND status = 'current'"
                if project
                else " WHERE status = 'current'"
            )
            current_facts = connection.execute(
                "SELECT count(*) FROM facts" + current_fact_scope, params
            ).fetchone()[0]
        counts["current_facts"] = current_facts
        counts["database_bytes"] = self.database_path.stat().st_size
        wal_path = self.database_path.with_name(self.database_path.name + "-wal")
        shm_path = self.database_path.with_name(self.database_path.name + "-shm")
        counts["wal_bytes"] = wal_path.stat().st_size if wal_path.exists() else 0
        counts["shm_bytes"] = shm_path.stat().st_size if shm_path.exists() else 0
        counts["storage_bytes"] = (
            counts["database_bytes"] + counts["wal_bytes"] + counts["shm_bytes"]
        )
        counts["project"] = project
        return counts
