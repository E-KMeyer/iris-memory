from __future__ import annotations

import hashlib

import pytest

from iris_memory.adapters import import_optmem


def _record(index: int, date: str, text: str) -> bytes:
    raw = f"#{index} {date} {text}".encode()
    assert len(raw) < 320
    return raw + b" " * (319 - len(raw)) + b"\n"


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
