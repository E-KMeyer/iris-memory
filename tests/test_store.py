from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from iris_memory import MemoryStore


def test_event_chain_is_valid_and_events_are_immutable(store):
    first = store.append_event("Project Atlas started", project="demo")
    second = store.append_event("The code graph is local", project="demo")

    assert first.seq < second.seq
    assert second.prev_hash == first.record_hash
    assert store.verify_chain() == (True, [])

    with store._connect() as connection, pytest.raises(Exception, match="immutable"):
        connection.execute("UPDATE events SET kind = 'changed' WHERE id = ?", (first.id,))

    with store._connect() as connection, pytest.raises(Exception, match="cannot be updated"):
        connection.execute(
            "UPDATE event_contents SET content = 'changed' WHERE event_id = ?", (first.id,)
        )

    with store._connect() as connection, pytest.raises(Exception, match="audit redaction"):
        connection.execute("DELETE FROM event_contents WHERE event_id = ?", (first.id,))


def test_parallel_writers_receive_unique_sequence_numbers(store):
    def write(index: int):
        return store.append_event(f"evento {index}", project="parallel")

    with ThreadPoolExecutor(max_workers=8) as pool:
        events = list(pool.map(write, range(64)))

    assert len({event.id for event in events}) == 64
    assert len({event.seq for event in events}) == 64
    assert store.verify_chain()[0]


def test_fact_supersession_preserves_history(store):
    old = store.add_fact(
        "Project Atlas",
        "uses",
        "remote index",
        project="demo",
        valid_from="2026-01-01T00:00:00+00:00",
    )
    new = store.add_fact(
        "Project Atlas",
        "uses",
        "local graph",
        project="demo",
        valid_from="2026-08-05T00:00:00+00:00",
    )

    with store._connect() as connection:
        old_row = connection.execute("SELECT * FROM facts WHERE id = ?", (old.id,)).fetchone()
    assert old_row["status"] == "superseded"
    assert old_row["valid_to"] == "2026-08-05T00:00:00.000000+00:00"
    assert new.supersedes_fact_id == old.id


def test_fact_creation_is_atomic_idempotent_and_project_scoped(store):
    fact = store.add_fact("Atlas", "uses", "local", project="demo")
    repeated = store.add_fact("Atlas", "uses", "local", project="demo")
    assert repeated.id == fact.id
    assert len(list(store.iter_events(project="demo"))) == 1

    foreign = store.append_event("foreign evidence", project="other")
    with pytest.raises(ValueError, match="different project"):
        store.add_fact(
            "Atlas",
            "uses",
            "foreign",
            project="demo",
            source_event_id=foreign.id,
        )


def test_backdated_supersession_is_rejected_without_orphan_event(store):
    store.add_fact("Atlas", "uses", "new", project="demo", valid_from="2026-08-05T00:00:00Z")
    before = len(list(store.iter_events(project="demo")))
    with pytest.raises(ValueError, match="must start after"):
        store.add_fact(
            "Atlas", "uses", "old", project="demo", valid_from="2026-01-01T00:00:00Z"
        )
    assert len(list(store.iter_events(project="demo"))) == before


def test_event_preserves_supplied_text_and_normalizes_timezones(store):
    event = store.append_event(
        "  evidence with whitespace  \n",
        project="demo",
        observed_at="2026-08-05T00:00:00-03:00",
    )
    assert event.content == "  evidence with whitespace  \n"
    assert event.observed_at == "2026-08-05T03:00:00.000000+00:00"


def test_chain_checkpoint_detects_tail_loss_and_malformed_metadata(store):
    store.append_event("first", project="demo")
    store.append_event("second", project="demo")
    with store._connect() as connection:
        connection.execute("UPDATE ledger_state SET event_count = event_count - 1")
        connection.commit()
    valid, errors = store.verify_chain()
    assert not valid
    assert any("checkpoint" in error for error in errors)

    with store._connect() as connection:
        connection.execute("DROP TRIGGER event_contents_immutable_update")
        connection.execute("UPDATE event_contents SET metadata_json = '{broken'")
        connection.commit()
    valid, errors = store.verify_chain()
    assert not valid
    assert any("cannot be verified" in error for error in errors)


def test_redaction_erases_payload_and_rebuildable_derivatives(store):
    from iris_memory.consolidation import consolidate
    from iris_memory.retrieval import HybridRetriever

    secret = store.append_event(
        "private-token-7391",
        project="demo",
        source_uri="doc://private-location",
        metadata={"private-label": "erase-me"},
    )
    store.add_fact(
        "Atlas",
        "has marker",
        "7391",
        project="demo",
        source_event_id=secret.id,
    )
    for index in range(15):
        store.append_event(f"public filler {index}", project="demo")
    consolidate(store, project="demo")

    redaction = store.redact_event(secret.id, reason="retention-policy")

    stored = store.get_event(secret.id)
    assert stored is not None
    assert stored.content is None
    assert stored.source_uri is None
    assert stored.metadata == {}
    assert stored.redacted
    assert redaction.target_event_id == secret.id
    assert HybridRetriever(store).search("private-token-7391", project="demo") == []
    with store._connect() as connection:
        assert connection.execute(
            "SELECT count(*) FROM facts WHERE project = 'demo'"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT count(*) FROM summaries WHERE project = 'demo'"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT count(*) FROM redactions WHERE target_event_id = ?", (secret.id,)
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT count(*) FROM event_contents WHERE event_id = ?", (secret.id,)
        ).fetchone()[0] == 0
    assert store.verify_chain() == (True, [])
    scoped_stats = store.stats(project="demo")
    assert scoped_stats["redactions"] == 1
    assert scoped_stats["events"] == scoped_stats["event_contents"] + 1
    with pytest.raises(ValueError, match="audit events cannot be redacted"):
        store.redact_event(redaction.audit_event_id, reason="not-allowed")


def test_open_and_create_fail_closed_for_unknown_databases(tmp_path):
    unknown_root = tmp_path / "unknown"
    unknown_root.mkdir()
    sqlite3.connect(unknown_root / "iris.sqlite3").close()
    with pytest.raises(ValueError, match="not an Iris Memory database"):
        MemoryStore(unknown_root)

    future = MemoryStore.create(tmp_path / "future")
    with future._connect() as connection:
        connection.execute("PRAGMA user_version = 999")
    with pytest.raises(ValueError, match="unsupported Iris schema 999"):
        MemoryStore.create(future.root)
