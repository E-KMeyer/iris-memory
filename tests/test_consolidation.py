from __future__ import annotations

from iris_memory.consolidation import consolidate
from iris_memory.retrieval import HybridRetriever


def test_four_ary_consolidation_is_incremental_and_rebuildable(store):
    for index in range(64):
        store.append_event(f"memory {index} for Project Atlas", project="demo")

    first = consolidate(store, project="demo", leaf_size=16, fanout=4, max_chars=200)
    second = consolidate(store, project="demo", leaf_size=16, fanout=4, max_chars=200)

    assert first.summaries_created == 5  # four leaves and one parent
    assert first.levels == 2
    assert first.events_covered == 64
    assert second.summaries_created == 0
    assert second.summaries_reused == 5

    with store._connect() as connection:
        top = connection.execute(
            "SELECT * FROM summaries WHERE project = 'demo' ORDER BY level DESC LIMIT 1"
        ).fetchone()
    assert top["start_seq"] < top["end_seq"]
    assert "Project Atlas" in top["text"]
    assert top["source_event_ids_json"] == "[]"
    assert top["source_summary_ids_json"] != "[]"
    hits = HybridRetriever(store).search("Project Atlas", project="demo", limit=20)
    assert any(hit.doc_type == "summary" and hit.metadata["level"] == 1 for hit in hits)


class _CountingSummarizer:
    def __init__(self, name, prefix):
        self.name = name
        self.prefix = prefix
        self.calls = 0

    def summarize(self, items, *, max_chars):
        self.calls += 1
        return f"{self.prefix}:" + "|".join(items)[:max_chars]


def test_summary_cache_keys_configuration_and_skips_reused_work(store):
    for index in range(16):
        store.append_event(f"event {index}", project="demo")

    first = _CountingSummarizer("first-v1", "FIRST")
    first_report = consolidate(store, project="demo", summarizer=first, max_chars=200)
    repeated = _CountingSummarizer("first-v1", "SHOULD-NOT-RUN")
    repeated_report = consolidate(store, project="demo", summarizer=repeated, max_chars=200)
    second = _CountingSummarizer("second-v1", "SECOND")
    second_report = consolidate(store, project="demo", summarizer=second, max_chars=200)

    assert first_report.summaries_created == 1
    assert first.calls == 1
    assert repeated_report.summaries_reused == 1
    assert repeated.calls == 0
    assert second_report.summaries_created == 1
    assert second.calls == 1
    with store._connect() as connection:
        row = connection.execute("SELECT text, summarizer FROM summaries").fetchone()
    assert row["text"].startswith("SECOND:")
    assert row["summarizer"] == "second-v1"


def test_missing_fts_or_corrupt_summary_is_rebuilt(store):
    for index in range(16):
        store.append_event(f"event {index}", project="demo")
    summarizer = _CountingSummarizer("stable-v1", "GOOD")
    consolidate(store, project="demo", summarizer=summarizer, max_chars=200)
    with store._write() as connection:
        connection.execute("UPDATE summaries SET text = 'CORRUPT'")
        connection.execute("DELETE FROM search_fts WHERE doc_type = 'summary'")

    repair = _CountingSummarizer("stable-v1", "GOOD")
    report = consolidate(store, project="demo", summarizer=repair, max_chars=200)

    assert report.summaries_created == 1
    assert repair.calls == 1
    with store._connect() as connection:
        row = connection.execute("SELECT text FROM summaries").fetchone()
        indexed = connection.execute(
            "SELECT count(*) FROM search_fts WHERE doc_type = 'summary'"
        ).fetchone()[0]
    assert row["text"].startswith("GOOD:")
    assert indexed == 1
