"""Structured command-line interface for Iris Memory."""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

from .adapters import import_graphify, import_optmem
from .consolidation import consolidate
from .context import ContextAssembler
from .retrieval import HybridRetriever
from .store import MemoryStore


def _store_path(value: str | None) -> Path:
    return Path(value or os.environ.get("IRIS_MEMORY_HOME", ".iris-memory"))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="iris-memory")
    parser.add_argument("--store", help="store directory (default: .iris-memory)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="create or open the local store")

    add = sub.add_parser("add", help="append one evidence event")
    add.add_argument("text", nargs="?", help="event text; omit to read UTF-8 from stdin")
    add.add_argument("--project", default="default")
    add.add_argument("--kind", default="note")
    add.add_argument("--source")
    add.add_argument("--observed-at")
    add.add_argument("--valid-from")
    add.add_argument("--valid-to")
    add.add_argument("--importance", type=float, default=0.5)
    add.add_argument("--metadata", default="{}", help="JSON object")

    fact = sub.add_parser("fact", help="add a temporal fact with provenance")
    fact.add_argument("subject")
    fact.add_argument("predicate")
    fact.add_argument("object")
    fact.add_argument("--project", default="default")
    fact.add_argument("--source")
    fact.add_argument("--valid-from")
    fact.add_argument("--confidence", type=float, default=1.0)
    fact.add_argument("--no-supersede", action="store_true")

    graph = sub.add_parser("import-graphify", help="import graphify-out/graph.json")
    graph.add_argument("path")
    graph.add_argument("--project", default="default")
    graph.add_argument(
        "--allow-shrink",
        action="store_true",
        help="accept a verified reduction in active graph nodes or edges",
    )
    graph.add_argument(
        "--reason",
        help="required audit reason when --allow-shrink removes graph identities",
    )
    graph.add_argument(
        "--reject-dangling",
        action="store_true",
        help="reject rather than materialize ambiguous endpoints missing from Graphify nodes",
    )

    optmem = sub.add_parser("import-optmem", help="import an OptMem LOG.txt")
    optmem.add_argument("path")
    optmem.add_argument("--project", default="default")

    search = sub.add_parser("search", help="hybrid local retrieval")
    search.add_argument("query")
    search.add_argument("--project", default="default")
    search.add_argument("--as-of")
    search.add_argument("--limit", type=int, default=20)
    search.add_argument("--graph-depth", type=int, default=2)
    search.add_argument("--json", action="store_true")

    context = sub.add_parser("context", help="assemble cited context under a token budget")
    context.add_argument("query")
    context.add_argument("--project", default="default")
    context.add_argument("--as-of")
    context.add_argument("--budget", type=int, default=2048)
    context.add_argument("--graph-depth", type=int, default=2)

    merge = sub.add_parser("consolidate", help="build multi-resolution summary caches")
    merge.add_argument("--project", default="default")
    merge.add_argument("--leaf-size", type=int, default=16)
    merge.add_argument("--fanout", type=int, default=4)
    merge.add_argument("--max-chars", type=int, default=800)

    verify = sub.add_parser("verify", help="verify the append-only hash chain")
    verify.add_argument("--json", action="store_true")

    forget = sub.add_parser(
        "forget",
        help="erase an event payload while preserving an audit proof",
    )
    forget.add_argument("event_id")
    forget.add_argument(
        "--reason",
        required=True,
        help="non-sensitive audit reason",
    )

    stats = sub.add_parser("stats", help="show local storage counts")
    stats.add_argument("--project")
    stats.add_argument("--json", action="store_true")
    return parser


def _open(args: argparse.Namespace) -> MemoryStore:
    return MemoryStore(_store_path(args.store))


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "init":
        store = MemoryStore.create(_store_path(args.store))
        print(f"Iris Memory ready at {store.root}")
        return 0

    try:
        store = _open(args)
        if args.command == "add":
            text = args.text if args.text is not None else sys.stdin.read()
            metadata = json.loads(args.metadata)
            if not isinstance(metadata, dict):
                raise ValueError("--metadata must be a JSON object")
            event = store.append_event(
                text,
                project=args.project,
                kind=args.kind,
                source_uri=args.source,
                observed_at=args.observed_at,
                valid_from=args.valid_from,
                valid_to=args.valid_to,
                importance=args.importance,
                metadata=metadata,
            )
            print(json.dumps(asdict(event), ensure_ascii=False, indent=2))
        elif args.command == "fact":
            fact = store.add_fact(
                args.subject,
                args.predicate,
                args.object,
                project=args.project,
                source_uri=args.source,
                valid_from=args.valid_from,
                confidence=args.confidence,
                supersede=not args.no_supersede,
            )
            print(json.dumps(asdict(fact), ensure_ascii=False, indent=2))
        elif args.command == "import-graphify":
            report = import_graphify(
                store,
                args.path,
                project=args.project,
                allow_shrink=args.allow_shrink,
                materialize_dangling=not args.reject_dangling,
                shrink_reason=args.reason,
            )
            print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
        elif args.command == "import-optmem":
            report = import_optmem(store, args.path, project=args.project)
            print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
        elif args.command == "search":
            hits = HybridRetriever(store).search(
                args.query,
                project=args.project,
                as_of=args.as_of,
                limit=args.limit,
                candidate_limit=max(50, args.limit),
                graph_depth=args.graph_depth,
            )
            if args.json:
                print(json.dumps([asdict(hit) for hit in hits], ensure_ascii=False, indent=2))
            else:
                for hit in hits:
                    print(f"{hit.score:.4f}\t{hit.doc_type}\t{hit.doc_id}\t{hit.text}")
        elif args.command == "context":
            pack = ContextAssembler(HybridRetriever(store)).assemble(
                args.query,
                project=args.project,
                as_of=args.as_of,
                budget_tokens=args.budget,
                graph_depth=args.graph_depth,
            )
            print(pack.text)
            print(f"\n<!-- estimated_tokens={pack.estimated_tokens} omitted={pack.omitted} -->")
        elif args.command == "consolidate":
            report = consolidate(
                store,
                project=args.project,
                leaf_size=args.leaf_size,
                fanout=args.fanout,
                max_chars=args.max_chars,
            )
            print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
        elif args.command == "verify":
            valid, errors = store.verify_chain()
            result = {"valid": valid, "errors": errors}
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                print("valid" if valid else "invalid")
                for error in errors:
                    print(f"- {error}")
            return 0 if valid else 2
        elif args.command == "forget":
            redaction = store.redact_event(args.event_id, reason=args.reason)
            print(json.dumps(asdict(redaction), ensure_ascii=False, indent=2))
        elif args.command == "stats":
            stats = store.stats(project=args.project)
            if args.json:
                print(json.dumps(stats, ensure_ascii=False, indent=2))
            else:
                for key, value in stats.items():
                    print(f"{key}: {value}")
        return 0
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
