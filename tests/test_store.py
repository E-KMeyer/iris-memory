from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from iris_memory import EventDraft, MemoryStore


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


def test_atomic_batch_preserves_global_order_payloads_and_search_rows(store):
    seed = store.append_event("seed", project="alpha")
    events = store.append_events(
        (
            EventDraft(
                "first batch event",
                project="alpha",
                observed_at="2026-08-05T00:00:00-03:00",
                metadata={"position": 1},
            ),
            EventDraft(
                "second batch event",
                project="beta",
                kind="observation",
                source_uri="synthetic://second",
                metadata={"position": 2},
            ),
            EventDraft("third batch event", project="alpha", importance=1),
        )
    )

    assert [event.seq for event in events] == list(
        range(seed.seq + 1, seed.seq + 1 + len(events))
    )
    assert events[0].prev_hash == seed.record_hash
    assert all(
        current.prev_hash == previous.record_hash
        for previous, current in zip(events[:-1], events[1:], strict=True)
    )
    assert events[0].observed_at == "2026-08-05T03:00:00.000000+00:00"
    assert events[1].metadata == {"position": 2}
    assert events[2].importance == 1.0
    with store._connect() as connection:
        assert connection.execute("SELECT count(*) FROM events").fetchone()[0] == 4
        assert connection.execute("SELECT count(*) FROM event_contents").fetchone()[0] == 4
        indexed = connection.execute(
            "SELECT doc_id FROM search_fts WHERE doc_type = 'event' ORDER BY rowid"
        ).fetchall()
    assert [row["doc_id"] for row in indexed] == [seed.id, *(event.id for event in events)]
    assert store.verify_chain() == (True, [])


def test_atomic_batch_prevalidates_every_item_and_empty_batch_is_a_noop(store):
    before = store.stats()

    assert store.append_events(()) == ()
    with pytest.raises(ValueError, match="content cannot be empty"):
        store.append_events(
            (
                EventDraft("would otherwise be valid", project="demo"),
                EventDraft("   ", project="demo"),
            )
        )
    with pytest.raises(ValueError, match="importance"):
        store.append_events((EventDraft("invalid bool", importance=True),))
    with pytest.raises(ValueError, match="JSON object"):
        store.append_events((EventDraft("invalid metadata", metadata=["not", "object"]),))

    assert store.stats() == before
    assert store.verify_chain() == (True, [])


def test_atomic_batch_rolls_back_envelopes_payloads_fts_and_checkpoint(store):
    seed = store.append_event("retained seed", project="demo")
    with store._connect() as connection:
        checkpoint_before = connection.execute(
            "SELECT event_count, head_hash FROM ledger_state WHERE id = 1"
        ).fetchone()
        connection.execute(
            """
            CREATE TRIGGER inject_batch_failure
            BEFORE INSERT ON event_contents
            WHEN NEW.content = 'explode'
            BEGIN
                SELECT RAISE(ABORT, 'injected batch failure');
            END
            """
        )
        connection.commit()

    with pytest.raises(sqlite3.IntegrityError, match="injected batch failure"):
        store.append_events(
            (
                EventDraft("temporary prefix", project="demo"),
                EventDraft("explode", project="demo"),
                EventDraft("unreached suffix", project="demo"),
            )
        )

    with store._connect() as connection:
        checkpoint_after = connection.execute(
            "SELECT event_count, head_hash FROM ledger_state WHERE id = 1"
        ).fetchone()
        assert connection.execute("SELECT count(*) FROM events").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM event_contents").fetchone()[0] == 1
        assert connection.execute(
            "SELECT count(*) FROM search_fts WHERE doc_type = 'event'"
        ).fetchone()[0] == 1
    assert tuple(checkpoint_after) == tuple(checkpoint_before)
    assert list(store.iter_events()) == [seed]
    assert store.verify_chain() == (True, [])


def test_atomic_batch_rolls_back_fts_when_final_checkpoint_update_fails(store):
    seed = store.append_event("retained seed", project="demo")
    with store._connect() as connection:
        checkpoint_before = connection.execute(
            "SELECT event_count, head_hash FROM ledger_state WHERE id = 1"
        ).fetchone()
        connection.execute(
            """
            CREATE TRIGGER inject_checkpoint_failure
            BEFORE UPDATE ON ledger_state
            WHEN NEW.event_count > OLD.event_count
            BEGIN
                SELECT RAISE(ABORT, 'injected checkpoint failure');
            END
            """
        )
        connection.commit()

    with pytest.raises(sqlite3.IntegrityError, match="injected checkpoint failure"):
        store.append_events(
            (
                EventDraft("indexed temporary prefix", project="demo"),
                EventDraft("indexed temporary suffix", project="demo"),
            )
        )

    with store._connect() as connection:
        checkpoint_after = connection.execute(
            "SELECT event_count, head_hash FROM ledger_state WHERE id = 1"
        ).fetchone()
        assert connection.execute("SELECT count(*) FROM events").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM event_contents").fetchone()[0] == 1
        assert connection.execute(
            "SELECT count(*) FROM search_fts WHERE doc_type = 'event'"
        ).fetchone()[0] == 1
    assert tuple(checkpoint_after) == tuple(checkpoint_before)
    assert list(store.iter_events()) == [seed]
    assert store.verify_chain() == (True, [])


def test_parallel_batches_occupy_contiguous_non_overlapping_ranges(store):
    def write(batch: int):
        return store.append_events(
            EventDraft(f"batch {batch} item {item}", project="parallel")
            for item in range(8)
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        batches = list(pool.map(write, range(12)))

    ranges = [(events[0].seq, events[-1].seq) for events in batches]
    assert all(end - start == 7 for start, end in ranges)
    all_sequences = [event.seq for events in batches for event in events]
    assert len(set(all_sequences)) == 96
    assert store.verify_chain() == (True, [])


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


def test_writes_fail_closed_when_checkpoint_head_does_not_match_tail(store):
    seed = store.append_event("retained seed", project="demo")
    with store._connect() as connection:
        connection.execute("UPDATE ledger_state SET head_hash = ?", ("f" * 64,))
        connection.commit()

    with pytest.raises(ValueError, match="head hash does not match"):
        store.append_event("rejected unit event", project="demo")
    with pytest.raises(ValueError, match="head hash does not match"):
        store.append_events((EventDraft("rejected batch event", project="demo"),))
    with pytest.raises(ValueError, match="head hash does not match"):
        store.add_fact("Atlas", "uses", "local", project="demo")

    with store._connect() as connection:
        assert connection.execute("SELECT count(*) FROM events").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM event_contents").fetchone()[0] == 1
        assert connection.execute(
            "SELECT count(*) FROM search_fts WHERE doc_type = 'event'"
        ).fetchone()[0] == 1
        checkpoint = connection.execute(
            "SELECT event_count, head_hash FROM ledger_state WHERE id = 1"
        ).fetchone()
    assert checkpoint["event_count"] == 1
    assert checkpoint["head_hash"] == "f" * 64
    assert list(store.iter_events()) == [seed]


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


def test_redaction_ignores_user_metadata_that_looks_like_a_replay_field(store):
    event = store.append_event(
        "erase even with arbitrary metadata",
        metadata={"replay_source_uri_hashes": "not-an-internal-contract"},
    )

    store.redact_event(event.id, reason="retention-policy")

    redacted = store.get_event(event.id)
    assert redacted is not None
    assert redacted.redacted
    assert redacted.content is None
    assert store.verify_chain() == (True, [])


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
