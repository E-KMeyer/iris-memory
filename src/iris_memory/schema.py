"""SQLite schema.

Event envelopes are append-only and chained by SHA-256. Payloads are kept in a
separate table so an explicit redaction can erase content without falsifying
the ledger. Every other table is a rebuildable projection or cache.
"""

SCHEMA_VERSION = 2
APPLICATION_ID = 1_230_129_491  # ASCII "IRIS"
SCHEMA_FINGERPRINT = "iris-memory-schema-v2-20260805-private-payloads"

DDL = r"""
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA synchronous = FULL;
PRAGMA busy_timeout = 10000;
PRAGMA application_id = 1230129491;
PRAGMA user_version = 2;

CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    project TEXT NOT NULL,
    kind TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    source_uri_hash TEXT NOT NULL,
    metadata_hash TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    valid_from TEXT,
    valid_to TEXT,
    importance REAL NOT NULL CHECK (importance >= 0.0 AND importance <= 1.0),
    hash_version INTEGER NOT NULL CHECK (hash_version = 2),
    prev_hash TEXT NOT NULL,
    record_hash TEXT NOT NULL UNIQUE
);

CREATE INDEX IF NOT EXISTS idx_events_project_seq ON events(project, seq);
CREATE INDEX IF NOT EXISTS idx_events_content_hash ON events(project, content_hash);

CREATE TRIGGER IF NOT EXISTS events_immutable_update
BEFORE UPDATE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are immutable');
END;

CREATE TABLE IF NOT EXISTS ledger_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    event_count INTEGER NOT NULL,
    head_hash TEXT NOT NULL
);

INSERT OR IGNORE INTO ledger_state(id, event_count, head_hash)
VALUES (1, 0, '0000000000000000000000000000000000000000000000000000000000000000');

CREATE TRIGGER IF NOT EXISTS events_immutable_delete
BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are immutable');
END;

CREATE TABLE IF NOT EXISTS event_contents (
    event_id TEXT PRIMARY KEY REFERENCES events(id),
    content TEXT NOT NULL,
    source_uri TEXT,
    metadata_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS redactions (
    target_event_id TEXT PRIMARY KEY REFERENCES events(id),
    audit_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    content_hash TEXT NOT NULL,
    source_uri_hash TEXT NOT NULL,
    metadata_hash TEXT NOT NULL,
    redacted_at TEXT NOT NULL,
    reason TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS event_contents_immutable_update
BEFORE UPDATE ON event_contents
BEGIN
    SELECT RAISE(ABORT, 'event contents cannot be updated');
END;

CREATE TRIGGER IF NOT EXISTS event_contents_guarded_delete
BEFORE DELETE ON event_contents
WHEN NOT EXISTS (
    SELECT 1 FROM redactions WHERE target_event_id = OLD.event_id
)
BEGIN
    SELECT RAISE(ABORT, 'event contents require an audit redaction before deletion');
END;

CREATE TRIGGER IF NOT EXISTS redactions_immutable_update
BEFORE UPDATE ON redactions
BEGIN
    SELECT RAISE(ABORT, 'redactions are immutable');
END;

CREATE TRIGGER IF NOT EXISTS redactions_immutable_delete
BEFORE DELETE ON redactions
BEGIN
    SELECT RAISE(ABORT, 'redactions are immutable');
END;

CREATE TABLE IF NOT EXISTS facts (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    subject TEXT NOT NULL,
    predicate TEXT NOT NULL,
    object TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    recorded_at TEXT NOT NULL,
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    status TEXT NOT NULL CHECK (status IN ('current', 'superseded', 'contested', 'retracted')),
    source_event_id TEXT NOT NULL REFERENCES events(id),
    supersedes_fact_id TEXT REFERENCES facts(id)
);

CREATE INDEX IF NOT EXISTS idx_facts_lookup
ON facts(project, subject, predicate, status, valid_from);

CREATE TABLE IF NOT EXISTS fact_evidence_links (
    fact_id TEXT NOT NULL REFERENCES facts(id),
    event_id TEXT NOT NULL REFERENCES events(id),
    confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    linked_at TEXT NOT NULL,
    PRIMARY KEY(fact_id, event_id)
);

CREATE TABLE IF NOT EXISTS graph_imports (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    source_path TEXT NOT NULL,
    source_digest TEXT NOT NULL,
    graph_digest TEXT NOT NULL,
    learning_digest TEXT,
    source_commit TEXT,
    imported_at TEXT NOT NULL,
    node_count INTEGER NOT NULL,
    source_node_count INTEGER NOT NULL,
    placeholder_node_count INTEGER NOT NULL,
    edge_count INTEGER NOT NULL,
    graph_blob_zlib BLOB NOT NULL,
    learning_blob_zlib BLOB,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    UNIQUE(project, source_digest)
);

CREATE TABLE IF NOT EXISTS graph_nodes (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    external_id TEXT NOT NULL,
    label TEXT NOT NULL,
    kind TEXT,
    source_file TEXT,
    source_location TEXT,
    confidence TEXT NOT NULL,
    community TEXT,
    learning_json TEXT NOT NULL DEFAULT '{}',
    attrs_json TEXT NOT NULL,
    import_id TEXT NOT NULL REFERENCES graph_imports(id),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    UNIQUE(project, external_id)
);

CREATE TABLE IF NOT EXISTS graph_import_activations (
    id TEXT PRIMARY KEY,
    import_id TEXT NOT NULL REFERENCES graph_imports(id),
    project TEXT NOT NULL,
    activated_at TEXT NOT NULL,
    removed_node_count INTEGER NOT NULL,
    removed_edge_count INTEGER NOT NULL,
    reason TEXT
);

CREATE INDEX IF NOT EXISTS idx_graph_nodes_project_active
ON graph_nodes(project, active);

CREATE TABLE IF NOT EXISTS graph_edges (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    source_node_id TEXT NOT NULL REFERENCES graph_nodes(id),
    target_node_id TEXT NOT NULL REFERENCES graph_nodes(id),
    relation TEXT NOT NULL,
    confidence TEXT NOT NULL,
    source_file TEXT,
    source_location TEXT,
    attrs_json TEXT NOT NULL,
    import_id TEXT NOT NULL REFERENCES graph_imports(id),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
);

CREATE INDEX IF NOT EXISTS idx_graph_edges_source
ON graph_edges(project, source_node_id, active);
CREATE INDEX IF NOT EXISTS idx_graph_edges_target
ON graph_edges(project, target_node_id, active);

CREATE TABLE IF NOT EXISTS summaries (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    level INTEGER NOT NULL,
    start_seq INTEGER NOT NULL,
    end_seq INTEGER NOT NULL,
    text TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    source_digest TEXT NOT NULL,
    config_digest TEXT NOT NULL,
    source_event_ids_json TEXT NOT NULL,
    source_summary_ids_json TEXT NOT NULL,
    summarizer TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(project, level, start_seq, end_seq)
);

CREATE INDEX IF NOT EXISTS idx_summaries_cover
ON summaries(project, start_seq, end_seq, level);

CREATE TABLE IF NOT EXISTS summary_state (
    project TEXT PRIMARY KEY,
    config_digest TEXT NOT NULL,
    high_water_seq INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(
    doc_type UNINDEXED,
    doc_id UNINDEXED,
    project UNINDEXED,
    text,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""
