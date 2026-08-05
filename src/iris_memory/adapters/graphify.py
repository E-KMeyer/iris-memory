"""Versioned adapter for Graphify's public NetworkX node-link JSON format.

Graphify remains an optional local producer. Iris does not import its private
Python API: it validates and compresses the source artifacts, then builds one
replaceable projection per project.
"""

from __future__ import annotations

import hashlib
import json
import uuid
import zlib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..store import MemoryStore, canonical_json, utc_now

CONFIDENCE = {"EXTRACTED", "INFERRED", "AMBIGUOUS"}


@dataclass(frozen=True, slots=True)
class GraphifyImport:
    id: str
    project: str
    source_path: str
    source_digest: str
    graph_digest: str
    learning_digest: str | None
    source_commit: str | None
    node_count: int
    source_node_count: int
    placeholder_node_count: int
    edge_count: int
    removed_node_count: int = 0
    removed_edge_count: int = 0
    reused: bool = False


def _stable_id(prefix: str, *parts: str) -> str:
    payload = "\x00".join(parts).encode("utf-8")
    return prefix + hashlib.sha256(payload).hexdigest()[:32]


def _confidence(value: Any) -> str:
    normalized = str(value or "AMBIGUOUS").upper()
    return normalized if normalized in CONFIDENCE else "AMBIGUOUS"


def _source_commit(data: dict[str, Any]) -> str | None:
    keys = ("built_at_commit", "git_commit", "commit", "source_commit")
    for key in keys:
        value = data.get(key)
        if value:
            return str(value)
    graph_meta = data.get("graph")
    if isinstance(graph_meta, dict):
        for key in keys:
            value = graph_meta.get(key)
            if value:
                return str(value)
    return None


def _resolve_learning_source(source_file: str, graph_path: Path) -> Path | None:
    if not source_file:
        return None
    requested = Path(source_file)
    if requested.is_absolute():
        return requested if requested.is_file() else None

    output_dir = graph_path.parent
    candidates: list[Path] = []
    marker = output_dir / ".graphify_root"
    try:
        recorded = marker.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        recorded = ""
    if recorded:
        recorded_path = Path(recorded)
        if recorded_path.is_absolute():
            candidates.append(recorded_path)
        else:
            candidates.extend((output_dir / recorded_path, output_dir.parent / recorded_path))
    if output_dir.name == "graphify-out":
        candidates.extend((output_dir.parent, output_dir))
    else:
        candidates.extend((output_dir, output_dir.parent))

    seen: set[Path] = set()
    for base in candidates:
        candidate = (base / requested).resolve()
        if candidate in seen:
            continue
        seen.add(candidate)
        if candidate.is_file():
            return candidate
    return None


def refresh_learning_staleness(entry: dict[str, Any], graph_path: str | Path) -> dict[str, Any]:
    """Recompute Graphify's file-level learning fingerprint without its runtime."""

    refreshed = dict(entry)
    source_file = str(entry.get("source_file") or "")
    if not source_file:
        refreshed["stale"] = False
        return refreshed
    source = _resolve_learning_source(source_file, Path(graph_path).resolve())
    stored = str(entry.get("code_fingerprint") or "")
    if source is None or not stored:
        refreshed["stale"] = True
        return refreshed
    current = hashlib.sha256(source.read_bytes()).hexdigest()
    refreshed["stale"] = current != stored
    return refreshed


def import_graphify(
    store: MemoryStore,
    graph_path: str | Path,
    *,
    project: str = "default",
    allow_shrink: bool = False,
    materialize_dangling: bool = True,
    shrink_reason: str | None = None,
) -> GraphifyImport:
    """Import one Graphify graph as a validated, reconstructible projection."""

    project = project.strip()
    if not project:
        raise ValueError("project cannot be empty")
    path = Path(graph_path).expanduser().resolve()
    raw = path.read_bytes()
    learning_path = path.parent / ".graphify_learning.json"
    learning_raw = learning_path.read_bytes() if learning_path.exists() else b""
    graph_digest = hashlib.sha256(raw).hexdigest()
    learning_digest = hashlib.sha256(learning_raw).hexdigest() if learning_raw else None
    digest_material = f"iris-graphify-v1\x00{graph_digest}\x00{learning_digest or ''}"
    digest = hashlib.sha256(digest_material.encode("ascii")).hexdigest()

    try:
        data = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid Graphify JSON: {path}") from exc
    if not isinstance(data, dict):
        raise ValueError("Graphify graph must be a JSON object")

    learning_nodes: dict[str, dict[str, Any]] = {}
    if learning_raw:
        try:
            learning_data = json.loads(learning_raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"invalid Graphify learning sidecar: {learning_path}") from exc
        raw_learning_nodes = learning_data.get("nodes") if isinstance(learning_data, dict) else None
        if not isinstance(raw_learning_nodes, dict):
            raise ValueError("Graphify learning sidecar must contain a `nodes` object")
        learning_nodes = {
            str(key): refresh_learning_staleness(value, path)
            for key, value in raw_learning_nodes.items()
            if isinstance(value, dict)
        }

    nodes = data.get("nodes")
    links = data.get("links") if "links" in data else data.get("edges")
    if not isinstance(nodes, list) or not isinstance(links, list):
        raise ValueError("Graphify graph must contain `nodes` and `links` arrays")

    external_ids: set[str] = set()
    parsed_nodes: list[dict[str, Any]] = []
    for node in nodes:
        if not isinstance(node, dict) or "id" not in node:
            raise ValueError("every Graphify node must be an object with an `id`")
        external_id = str(node["id"])
        if external_id in external_ids:
            raise ValueError(f"duplicate Graphify node id: {external_id}")
        external_ids.add(external_id)
        parsed_nodes.append(node)

    parsed_edges: list[dict[str, Any]] = []
    missing_endpoint_ids: set[str] = set()
    occurrences: Counter[str] = Counter()
    for edge in links:
        if not isinstance(edge, dict) or "source" not in edge or "target" not in edge:
            raise ValueError("every Graphify link needs `source` and `target`")
        has_legacy_direction = "_src" in edge or "_tgt" in edge
        if has_legacy_direction and not ("_src" in edge and "_tgt" in edge):
            raise ValueError("Graphify legacy direction requires both `_src` and `_tgt`")
        external_source = str(edge.get("_src", edge["source"]))
        external_target = str(edge.get("_tgt", edge["target"]))
        relation = str(edge.get("relation", edge.get("type", "related_to")))
        fingerprint = canonical_json(edge)
        occurrence = occurrences[fingerprint]
        occurrences[fingerprint] += 1
        edge_id = _stable_id(
            "ge_",
            project,
            external_source,
            external_target,
            relation,
            fingerprint,
            str(occurrence),
        )
        parsed_edges.append(
            {
                "raw": edge,
                "external_source": external_source,
                "external_target": external_target,
                "relation": relation,
                "id": edge_id,
            }
        )
        for endpoint in (external_source, external_target):
            if endpoint not in external_ids:
                missing_endpoint_ids.add(endpoint)

    if missing_endpoint_ids and not materialize_dangling:
        preview = ", ".join(sorted(missing_endpoint_ids)[:5])
        suffix = " ..." if len(missing_endpoint_ids) > 5 else ""
        raise ValueError(
            f"Graphify links reference nodes absent from the snapshot: {preview}{suffix}"
        )

    source_node_count = len(parsed_nodes)
    for external_id in sorted(missing_endpoint_ids):
        external_ids.add(external_id)
        parsed_nodes.append(
            {
                "id": external_id,
                "label": external_id,
                "file_type": "external_reference",
                "confidence": "AMBIGUOUS",
                "_iris_placeholder": True,
                "_iris_placeholder_reason": "dangling_graphify_endpoint",
            }
        )

    proposed_node_ids = set(external_ids)
    proposed_edge_ids = {str(edge["id"]) for edge in parsed_edges}
    source_commit = _source_commit(data)
    imported_at = utc_now()
    compressed_graph = zlib.compress(raw, level=9)
    compressed_learning = zlib.compress(learning_raw, level=9) if learning_raw else None

    with store._write() as connection:
        existing = connection.execute(
            "SELECT * FROM graph_imports WHERE project = ? AND source_digest = ?",
            (project, digest),
        ).fetchone()
        if existing and existing["active"]:
            return GraphifyImport(
                id=existing["id"],
                project=project,
                source_path=existing["source_path"],
                source_digest=digest,
                graph_digest=existing["graph_digest"],
                learning_digest=existing["learning_digest"],
                source_commit=existing["source_commit"],
                node_count=existing["node_count"],
                source_node_count=existing["source_node_count"],
                placeholder_node_count=existing["placeholder_node_count"],
                edge_count=existing["edge_count"],
                reused=True,
            )

        active_node_ids = {
            row[0]
            for row in connection.execute(
                "SELECT external_id FROM graph_nodes WHERE project = ? AND active = 1",
                (project,),
            )
        }
        active_edge_ids = {
            row[0]
            for row in connection.execute(
                "SELECT id FROM graph_edges WHERE project = ? AND active = 1",
                (project,),
            )
        }
        removed_nodes = active_node_ids - proposed_node_ids
        removed_edges = active_edge_ids - proposed_edge_ids
        if not allow_shrink and (removed_nodes or removed_edges):
            node_preview = ", ".join(sorted(removed_nodes)[:3]) or "none"
            edge_preview = ", ".join(sorted(removed_edges)[:3]) or "none"
            raise ValueError(
                "Graphify snapshot removes previously active identities: "
                f"{len(removed_nodes)} node(s) [{node_preview}], "
                f"{len(removed_edges)} edge(s) [{edge_preview}]. "
                "Inspect the Graphify run and retry with allow_shrink=True only for "
                "a verified deletion or refactor."
            )
        if allow_shrink and (removed_nodes or removed_edges) and not (shrink_reason or "").strip():
            raise ValueError("a non-empty shrink_reason is required for a destructive graph change")

        import_id = existing["id"] if existing else f"gimp_{uuid.uuid4().hex}"
        connection.execute("UPDATE graph_imports SET active = 0 WHERE project = ?", (project,))
        if existing:
            connection.execute(
                """
                UPDATE graph_imports SET
                    source_path = ?, graph_digest = ?, learning_digest = ?,
                    source_commit = ?, imported_at = ?, node_count = ?,
                    source_node_count = ?, placeholder_node_count = ?, edge_count = ?,
                    graph_blob_zlib = ?, learning_blob_zlib = ?, active = 1
                WHERE id = ?
                """,
                (
                    str(path),
                    graph_digest,
                    learning_digest,
                    source_commit,
                    imported_at,
                    len(parsed_nodes),
                    source_node_count,
                    len(missing_endpoint_ids),
                    len(parsed_edges),
                    compressed_graph,
                    compressed_learning,
                    import_id,
                ),
            )
        else:
            connection.execute(
                """
                INSERT INTO graph_imports(
                    id, project, source_path, source_digest, graph_digest,
                    learning_digest, source_commit, imported_at, node_count,
                    source_node_count, placeholder_node_count, edge_count,
                    graph_blob_zlib, learning_blob_zlib, active
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    import_id,
                    project,
                    str(path),
                    digest,
                    graph_digest,
                    learning_digest,
                    source_commit,
                    imported_at,
                    len(parsed_nodes),
                    source_node_count,
                    len(missing_endpoint_ids),
                    len(parsed_edges),
                    compressed_graph,
                    compressed_learning,
                ),
            )

        connection.execute("UPDATE graph_edges SET active = 0 WHERE project = ?", (project,))
        connection.execute("UPDATE graph_nodes SET active = 0 WHERE project = ?", (project,))
        connection.execute(
            "DELETE FROM search_fts WHERE project = ? AND doc_type IN ('graph_node', 'graph_edge')",
            (project,),
        )

        node_ids: dict[str, str] = {}
        node_labels: dict[str, str] = {}
        search_rows: list[tuple[str, str, str, str]] = []
        for node in parsed_nodes:
            external_id = str(node["id"])
            node_id = _stable_id("gn_", project, external_id)
            node_ids[external_id] = node_id
            label = str(node.get("label") or external_id)
            node_labels[external_id] = label
            kind = node.get("file_type", node.get("type", node.get("kind")))
            known = {
                "id",
                "label",
                "file_type",
                "type",
                "kind",
                "source_file",
                "source_location",
                "confidence",
                "community",
                "community_name",
                "norm_label",
            }
            attrs = {key: value for key, value in node.items() if key not in known}
            community = node.get("community_name", node.get("community"))
            connection.execute(
                """
                INSERT INTO graph_nodes(
                    id, project, external_id, label, kind, source_file,
                    source_location, confidence, community, learning_json, attrs_json,
                    import_id, active
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(project, external_id) DO UPDATE SET
                    label = excluded.label, kind = excluded.kind,
                    source_file = excluded.source_file,
                    source_location = excluded.source_location,
                    confidence = excluded.confidence, community = excluded.community,
                    learning_json = excluded.learning_json, attrs_json = excluded.attrs_json,
                    import_id = excluded.import_id, active = 1
                """,
                (
                    node_id,
                    project,
                    external_id,
                    label,
                    kind,
                    node.get("source_file"),
                    node.get("source_location"),
                    _confidence(node.get("confidence", "EXTRACTED")),
                    None if community is None else str(community),
                    canonical_json(learning_nodes.get(external_id, {})),
                    canonical_json(attrs),
                    import_id,
                ),
            )
            search_rows.append(
                (
                    "graph_node",
                    node_id,
                    project,
                    " ".join(
                        part
                        for part in (
                            label,
                            str(kind or ""),
                            str(node.get("source_file", "")),
                            str(community or ""),
                        )
                        if part
                    ),
                )
            )

        for parsed_edge in parsed_edges:
            edge = parsed_edge["raw"]
            external_source = str(parsed_edge["external_source"])
            external_target = str(parsed_edge["external_target"])
            relation = str(parsed_edge["relation"])
            edge_id = str(parsed_edge["id"])
            known = {
                "source",
                "target",
                "_src",
                "_tgt",
                "relation",
                "type",
                "confidence",
                "source_file",
                "source_location",
                "key",
            }
            attrs = {key: value for key, value in edge.items() if key not in known}
            connection.execute(
                """
                INSERT INTO graph_edges(
                    id, project, source_node_id, target_node_id, relation,
                    confidence, source_file, source_location, attrs_json, import_id, active
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(id) DO UPDATE SET
                    project = excluded.project,
                    source_node_id = excluded.source_node_id,
                    target_node_id = excluded.target_node_id,
                    relation = excluded.relation,
                    confidence = excluded.confidence,
                    source_file = excluded.source_file,
                    source_location = excluded.source_location,
                    attrs_json = excluded.attrs_json,
                    import_id = excluded.import_id,
                    active = 1
                """,
                (
                    edge_id,
                    project,
                    node_ids[external_source],
                    node_ids[external_target],
                    relation,
                    _confidence(edge.get("confidence")),
                    edge.get("source_file"),
                    edge.get("source_location"),
                    canonical_json(attrs),
                    import_id,
                ),
            )
            search_rows.append(
                (
                    "graph_edge",
                    edge_id,
                    project,
                    f"{node_labels[external_source]} {relation} "
                    f"{node_labels[external_target]}",
                )
            )

        # The project-wide graph FTS rows were deleted once above. Calling
        # `_index_document` here would repeat an unindexed DELETE for every row,
        # making a rebuild quadratic as the FTS table grows.
        connection.executemany(
            "INSERT INTO search_fts(doc_type, doc_id, project, text) VALUES (?, ?, ?, ?)",
            search_rows,
        )

        persisted_nodes = connection.execute(
            "SELECT count(*) FROM graph_nodes WHERE project = ? AND active = 1",
            (project,),
        ).fetchone()[0]
        persisted_edges = connection.execute(
            "SELECT count(*) FROM graph_edges WHERE project = ? AND active = 1",
            (project,),
        ).fetchone()[0]
        persisted_search_rows = connection.execute(
            """
            SELECT count(*) FROM search_fts
            WHERE project = ? AND doc_type IN ('graph_node', 'graph_edge')
            """,
            (project,),
        ).fetchone()[0]
        if (
            persisted_nodes != len(parsed_nodes)
            or persisted_edges != len(parsed_edges)
            or persisted_search_rows != len(search_rows)
        ):
            raise ValueError(
                "Graphify projection count mismatch after import; transaction was rolled back"
            )
        connection.execute(
            """
            INSERT INTO graph_import_activations(
                id, import_id, project, activated_at, removed_node_count,
                removed_edge_count, reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"gact_{uuid.uuid4().hex}",
                import_id,
                project,
                imported_at,
                len(removed_nodes),
                len(removed_edges),
                (shrink_reason or "").strip() or None,
            ),
        )

    return GraphifyImport(
        id=import_id,
        project=project,
        source_path=str(path),
        source_digest=digest,
        graph_digest=graph_digest,
        learning_digest=learning_digest,
        source_commit=source_commit,
        node_count=len(parsed_nodes),
        source_node_count=source_node_count,
        placeholder_node_count=len(missing_endpoint_ids),
        edge_count=len(parsed_edges),
        removed_node_count=len(removed_nodes),
        removed_edge_count=len(removed_edges),
    )
