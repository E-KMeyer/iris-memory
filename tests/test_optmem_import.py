from __future__ import annotations

import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from iris_memory.adapters import import_optmem
from iris_memory.retrieval import HybridRetriever


def _record(index: int, date: str, text: str) -> bytes:
    raw = f"#{index} {date} {text}".encode()
    assert len(raw) < 320
    return raw + b" " * (319 - len(raw)) + b"\n"


def _redact_without_replay_alias(store, target, *, reason: str) -> None:
    """Simulate a valid redaction written before replay aliases existed."""

    with store._connect() as connection:
        envelope = connection.execute(
            "SELECT source_uri_hash, metadata_hash FROM events WHERE id = ?", (target.id,)
        ).fetchone()
    audit = store.append_event(
        f"Payload redacted for event {target.id}",
        project=target.project,
        kind="redaction_audit",
        valid_from=target.recorded_at,
        importance=1.0,
        metadata={
            "target_event_id": target.id,
            "target_content_hash": target.content_hash,
            "target_source_uri_hash": envelope["source_uri_hash"],
            "target_metadata_hash": envelope["metadata_hash"],
            "reason": reason,
        },
    )
    with store._connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """
            INSERT INTO redactions(
                target_event_id, audit_event_id, content_hash, source_uri_hash,
                metadata_hash, redacted_at, reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                target.id,
                audit.id,
                target.content_hash,
                envelope["source_uri_hash"],
                envelope["metadata_hash"],
                audit.recorded_at,
                reason,
            ),
        )
        connection.execute(
            "DELETE FROM search_fts WHERE doc_type = 'event' AND doc_id IN (?, ?)",
            (target.id, audit.id),
        )
        connection.execute("DELETE FROM event_contents WHERE event_id = ?", (target.id,))
        connection.commit()


def test_optmem_log_import_is_strict_and_idempotent(store, tmp_path):
    log = tmp_path / "LOG.txt"
    log.write_bytes(
        _record(0, "2026-08-04", "Project Atlas started")
        + _record(1, "2026-08-05", "Graphify local")
    )

    first = import_optmem(store, log, project="demo")
    second = import_optmem(store, log, project="demo")

    assert first.imported == 2
    assert second.imported == 0
    assert second.reused == 2
    assert [event.content for event in store.iter_events(project="demo")] == [
        "Project Atlas started",
        "Graphify local",
    ]


def test_reimporting_an_extended_log_only_imports_new_records(store, tmp_path):
    log = tmp_path / "LOG.txt"
    log.write_bytes(
        _record(0, "2026-08-04", "Project Atlas started")
        + _record(1, "2026-08-05", "Graphify local")
    )
    first = import_optmem(store, log, project="demo")

    log.write_bytes(log.read_bytes() + _record(2, "2026-08-06", "Índice incremental"))
    second = import_optmem(store, log, project="demo")

    assert first.imported == 2
    assert second.imported == 1
    assert second.reused == 2
    assert [event.content for event in store.iter_events(project="demo")] == [
        "Project Atlas started",
        "Graphify local",
        "Índice incremental",
    ]


def test_truncated_source_is_rejected_without_removing_imported_history(store, tmp_path):
    log = tmp_path / "LOG.txt"
    first_record = _record(0, "2026-08-04", "Project Atlas started")
    second_record = _record(1, "2026-08-05", "must remain accounted for")
    log.write_bytes(first_record + second_record)
    import_optmem(store, log, project="demo")
    log.write_bytes(first_record)

    with pytest.raises(ValueError, match=r"truncation detected.*record #1"):
        import_optmem(store, log, project="demo")

    assert [event.content for event in store.iter_events(project="demo")] == [
        "Project Atlas started",
        "must remain accounted for",
    ]
    assert store.verify_chain() == (True, [])


def test_truncated_source_is_rejected_after_tail_record_redaction(store, tmp_path):
    log = tmp_path / "LOG.txt"
    first_record = _record(0, "2026-08-04", "retained prefix")
    second_record = _record(1, "2026-08-05", "erased tail")
    log.write_bytes(first_record + second_record)
    import_optmem(store, log, project="demo")
    target = next(
        event
        for event in store.iter_events(project="demo")
        if event.kind == "optmem_note" and event.metadata["original_id"] == 1
    )
    store.redact_event(target.id, reason="retention-policy")
    log.write_bytes(first_record)

    with pytest.raises(ValueError, match=r"truncation detected.*record #1"):
        import_optmem(store, log, project="demo")

    optmem_events = [
        event for event in store.iter_events(project="demo") if event.kind == "optmem_note"
    ]
    assert [event.content for event in optmem_events] == ["retained prefix", None]
    assert store.verify_chain() == (True, [])


def test_rewritten_redacted_record_padding_is_rejected(store, tmp_path):
    log = tmp_path / "LOG.txt"
    original = _record(0, "2026-08-04", "erased marker")
    log.write_bytes(original)
    import_optmem(store, log, project="demo")
    target = next(store.iter_events(project="demo"))
    store.redact_event(target.id, reason="retention-policy")
    rewritten = bytearray(original)
    rewritten[-2] = ord("\n")
    log.write_bytes(bytes(rewritten))

    with pytest.raises(ValueError, match=r"rewrite detected.*record #0"):
        import_optmem(store, log, project="demo")

    optmem_events = [
        event for event in store.iter_events(project="demo") if event.kind == "optmem_note"
    ]
    assert [event.content for event in optmem_events] == [None]
    assert store.verify_chain() == (True, [])


def test_import_prevalidates_the_complete_log_before_writing(store, tmp_path):
    log = tmp_path / "LOG.txt"
    log.write_bytes(
        _record(0, "2026-08-04", "registro válido") + _record(9, "2026-08-05", "id físico inválido")
    )

    with pytest.raises(ValueError, match="physical position #1"):
        import_optmem(store, log, project="demo")

    assert list(store.iter_events(project="demo")) == []


def test_import_prevalidates_calendar_dates_before_writing(store, tmp_path):
    log = tmp_path / "LOG.txt"
    log.write_bytes(
        _record(0, "2026-08-04", "registro válido") + _record(1, "2026-99-99", "data impossível")
    )

    with pytest.raises(ValueError, match="invalid OptMem date"):
        import_optmem(store, log, project="demo")

    assert list(store.iter_events(project="demo")) == []


def test_rewritten_imported_record_is_rejected_without_partial_append(store, tmp_path):
    log = tmp_path / "LOG.txt"
    log.write_bytes(
        _record(0, "2026-08-04", "original") + _record(1, "2026-08-05", "permanece igual")
    )
    import_optmem(store, log, project="demo")

    # Record #2 is new, but the later preflight over the full source must reject
    # rewritten record #1 before #2 can be appended.
    log.write_bytes(
        _record(0, "2026-08-04", "original")
        + _record(1, "2026-08-05", "foi reescrito")
        + _record(2, "2026-08-06", "não deve ser importado")
    )

    with pytest.raises(ValueError, match=r"rewrite detected.*record #1"):
        import_optmem(store, log, project="demo")

    assert [event.content for event in store.iter_events(project="demo")] == [
        "original",
        "permanece igual",
    ]


def test_import_rolls_back_all_new_records_when_storage_fails(store, tmp_path):
    log = tmp_path / "LOG.txt"
    log.write_bytes(
        _record(0, "2026-08-04", "temporary prefix")
        + _record(1, "2026-08-05", "explode")
    )
    with store._connect() as connection:
        connection.execute(
            """
            CREATE TRIGGER inject_optmem_failure
            BEFORE INSERT ON event_contents
            WHEN NEW.content = 'explode'
            BEGIN
                SELECT RAISE(ABORT, 'injected OptMem failure');
            END
            """
        )
        connection.commit()

    with pytest.raises(sqlite3.IntegrityError, match="injected OptMem failure"):
        import_optmem(store, log, project="demo")

    assert list(store.iter_events(project="demo")) == []
    assert store.verify_chain() == (True, [])


def test_reimport_does_not_resurrect_a_redacted_record(store, tmp_path):
    log = tmp_path / "LOG.txt"
    marker = "retention-marker-8842"
    original = _record(0, "2026-08-04", marker)
    log.write_bytes(original)
    first = import_optmem(store, log, project="demo")
    imported = next(store.iter_events(project="demo"))

    store.redact_event(imported.id, reason="retention-policy")
    log.write_bytes(original + _record(1, "2026-08-05", "new retained record"))
    second = import_optmem(store, log, project="demo")

    assert first.imported == 1
    assert second.imported == 1
    assert second.reused == 1
    events = list(store.iter_events(project="demo"))
    assert len(events) == 3
    assert events[0].redacted
    assert events[1].kind == "redaction_audit"
    assert events[1].metadata["replay_tombstone_version"] == 2
    assert events[1].metadata["optmem_record_ordinal"] == 0
    assert events[1].metadata["optmem_record_digest"] == hashlib.sha256(
        original
    ).hexdigest()
    assert len(events[1].metadata["optmem_source_identity_hash"]) == 64
    assert "source_log" not in events[1].metadata
    optmem_events = [event for event in events if event.kind == "optmem_note"]
    assert [event.content for event in optmem_events] == [None, "new retained record"]
    assert HybridRetriever(store).search(marker, project="demo") == []
    assert store.verify_chain() == (True, [])


def test_v1_replay_tombstone_fails_closed_without_record_digest(store, tmp_path):
    log = tmp_path / "LOG.txt"
    original = _record(0, "2026-08-04", "legacy secret")
    log.write_bytes(original)
    old_source_digest = hashlib.sha256(original).hexdigest()
    legacy = store.append_event(
        "legacy secret",
        project="demo",
        kind="optmem_note",
        source_uri=f"optmem://{old_source_digest}/0",
        observed_at="2026-08-04T00:00:00+00:00",
        metadata={
            "import": "optmem",
            "original_id": 0,
            "source_log": str(log.resolve()),
            "source_digest": old_source_digest,
        },
    )
    store.redact_event(legacy.id, reason="retention-policy")
    log.write_bytes(original + _record(1, "2026-08-05", "new retained record"))

    with pytest.raises(ValueError, match="tombstone v1 is ambiguous"):
        import_optmem(store, log, project="demo")

    optmem_events = [
        event for event in store.iter_events(project="demo") if event.kind == "optmem_note"
    ]
    assert [event.content for event in optmem_events] == [None]
    assert HybridRetriever(store).search("legacy secret", project="demo") == []
    assert store.verify_chain() == (True, [])


def test_extended_log_honors_a_legacy_redaction_without_a_replay_alias(store, tmp_path):
    log = tmp_path / "LOG.txt"
    original = _record(0, "2026-08-04", "pre-alias erased secret")
    log.write_bytes(original)
    old_source_digest = hashlib.sha256(original).hexdigest()
    target = store.append_event(
        "pre-alias erased secret",
        project="demo",
        kind="optmem_note",
        source_uri=f"optmem://{old_source_digest}/0",
        observed_at="2026-08-04T00:00:00+00:00",
        metadata={
            "import": "optmem",
            "original_id": 0,
            "source_log": str(log.resolve()),
            "source_digest": old_source_digest,
        },
    )
    with store._connect() as connection:
        envelope = connection.execute(
            "SELECT source_uri_hash, metadata_hash FROM events WHERE id = ?", (target.id,)
        ).fetchone()
    reason = "legacy-retention-policy"
    audit = store.append_event(
        f"Payload redacted for event {target.id}",
        project="demo",
        kind="redaction_audit",
        valid_from=target.recorded_at,
        importance=1.0,
        metadata={
            "target_event_id": target.id,
            "target_content_hash": target.content_hash,
            "target_source_uri_hash": envelope["source_uri_hash"],
            "target_metadata_hash": envelope["metadata_hash"],
            "reason": reason,
        },
    )
    with store._connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """
            INSERT INTO redactions(
                target_event_id, audit_event_id, content_hash, source_uri_hash,
                metadata_hash, redacted_at, reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                target.id,
                audit.id,
                target.content_hash,
                envelope["source_uri_hash"],
                envelope["metadata_hash"],
                audit.recorded_at,
                reason,
            ),
        )
        connection.execute(
            "DELETE FROM search_fts WHERE doc_type = 'event' AND doc_id IN (?, ?)",
            (target.id, audit.id),
        )
        connection.execute("DELETE FROM event_contents WHERE event_id = ?", (target.id,))
        connection.commit()
    log.write_bytes(original + _record(1, "2026-08-05", "new safe record"))

    report = import_optmem(store, log, project="demo")

    assert report.imported == 1
    assert report.reused == 1
    optmem_events = [
        event for event in store.iter_events(project="demo") if event.kind == "optmem_note"
    ]
    assert [event.content for event in optmem_events] == [None, "new safe record"]
    assert HybridRetriever(store).search("pre-alias erased secret", project="demo") == []
    assert store.verify_chain() == (True, [])


@pytest.mark.parametrize("mutation", ["padding", "date"])
def test_rewritten_legacy_redaction_fails_closed_before_import(
    store, tmp_path, mutation
):
    log = tmp_path / "LOG.txt"
    original = _record(0, "2026-08-04", "legacy erased marker")
    log.write_bytes(original)
    old_source_digest = hashlib.sha256(original).hexdigest()
    target = store.append_event(
        "legacy erased marker",
        project="demo",
        kind="optmem_note",
        source_uri=f"optmem://{old_source_digest}/0",
        observed_at="2026-08-04T00:00:00+00:00",
        metadata={
            "import": "optmem",
            "original_id": 0,
            "source_log": str(log.resolve()),
            "source_digest": old_source_digest,
        },
    )
    _redact_without_replay_alias(store, target, reason="legacy-retention-policy")
    if mutation == "padding":
        rewritten = bytearray(original)
        rewritten[-2] = ord("\n")
        first_record = bytes(rewritten)
    else:
        first_record = _record(0, "2026-08-03", "legacy erased marker")
    log.write_bytes(first_record + _record(1, "2026-08-05", "must not be imported"))

    with pytest.raises(ValueError, match="ambiguous after a legacy redaction"):
        import_optmem(store, log, project="demo")

    optmem_events = [
        event for event in store.iter_events(project="demo") if event.kind == "optmem_note"
    ]
    assert [event.content for event in optmem_events] == [None]
    assert HybridRetriever(store).search("legacy erased marker", project="demo") == []
    assert store.verify_chain() == (True, [])


def test_concurrent_imports_commit_one_copy_per_source_record(store, tmp_path):
    log = tmp_path / "LOG.txt"
    log.write_bytes(
        _record(0, "2026-08-04", "first concurrent record")
        + _record(1, "2026-08-05", "second concurrent record")
    )
    barrier = Barrier(2)

    def run_import():
        barrier.wait()
        return import_optmem(store, log, project="demo")

    with ThreadPoolExecutor(max_workers=2) as pool:
        reports = list(pool.map(lambda _index: run_import(), range(2)))

    assert sorted(report.imported for report in reports) == [0, 2]
    assert sorted(report.reused for report in reports) == [0, 2]
    imported = [
        event for event in store.iter_events(project="demo") if event.kind == "optmem_note"
    ]
    assert len(imported) == 2
    assert store.verify_chain() == (True, [])


def test_import_reuses_events_written_by_the_previous_uri_scheme(store, tmp_path):
    log = tmp_path / "LOG.txt"
    raw = _record(0, "2026-08-04", "importação anterior")
    log.write_bytes(raw)
    old_source_digest = hashlib.sha256(raw).hexdigest()
    store.append_event(
        "importação anterior",
        project="demo",
        kind="optmem_note",
        source_uri=f"optmem://{old_source_digest}/0",
        observed_at="2026-08-04T00:00:00+00:00",
        metadata={
            "import": "optmem",
            "original_id": 0,
            "source_log": str(log.resolve()),
            "source_digest": old_source_digest,
        },
    )

    report = import_optmem(store, log, project=" demo ")

    assert report.project == "demo"
    assert report.imported == 0
    assert report.reused == 1
    assert [event.content for event in store.iter_events(project="demo")] == ["importação anterior"]
