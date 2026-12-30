"""Paired retrieval-only replay. No answer generation or network transport.

Use a fresh temporary journal. Commit only the recorded response for each turn
to both arms' shared history. Never condition later turns on hypothetical answers.
The default reuses the full arm's recorded ranking. --verify-ranker also executes
that arm and compares all ranked IDs, including order, without any cloud request.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from engine.graph.workflow import gather, intake, partition, remember, understand
from engine.graph.runtime import Store
from engine.graph.state import Context
from engine.models.reader import Offline
from engine.routing.intent import Decision
from public_ingest import _document, library, source_files
from zhangheng.agent import Task


def require(condition, message):
    if not condition:
        raise ValueError(message)


def used_ranker(trace):
    return any(item.get("tool") == "BERT 重排" for item in trace)


def compare_hierarchy(idx, docs):
    """Reparse the original input with styles only and compare accepted tree nodes."""
    by_source = {}
    for doc in idx.docs:
        row = idx.meta[doc["id"]]
        by_source.setdefault(doc["source"], {})[row["line"]] = row
    fields = (
        "heading",
        "kind",
        "level",
        "label",
        "parent",
        "path",
        "path_labels",
        "article",
        "toc_page",
    )
    summary = Counter()
    for source in source_files(docs):
        info, rows = _document(source, None, None)
        observed = by_source[info["id"] + ".jsonl"]
        accepted = {r["line"]: r for r in rows if r["safe"]}
        summary["changed_safe_rows"] += len(set(observed) ^ set(accepted))
        changed = False
        for line in set(observed) & set(accepted):
            a, b = observed[line], accepted[line]
            require(a["text"] == b["text"], "Document parse mismatch")
            b["path"] = [n for n in b["path"] if n in accepted]
            b["path_labels"] = [accepted[n]["label"] for n in b["path"]]
            summary["compared_rows"] += 1
            summary["changed_heading"] += a["heading"] != b["heading"]
            summary["changed_parent"] += a["parent"] != b["parent"]
            changed_here = any(a[name] != b[name] for name in fields)
            summary["changed_any"] += changed_here
            changed |= changed_here
        summary["changed_documents"] += changed or set(observed) != set(accepted)
    return dict(summary)


def scope(state):
    projects = state.get("projects", [])
    return dict(
        project=projects[0] if len(projects) == 1 else "",
        choices=len(projects),
        direct=bool(state.get("direct")),
        overview=state.get("intent") == "overview",
    )


def retrieve(store, run, model, route_only=False):
    """Run the production graph only through gather on the previous turns' memory."""
    sid = run["session_id"]
    task = Task(store.index(), model)
    task.node_times = []
    rt = SimpleNamespace(context=Context(store, task, None))
    state = dict(sid=sid, rid=run["id"], question=run["question"], template=None, project=None)
    with store.journal.using(store.journal.load(sid)):
        snap = store.journal.view
        require(snap.turn == run["context"]["turn"], "Input journal out of order")
        path = []
        nodes = (intake, understand, remember, partition, gather)
        for node in nodes[:-1] if route_only else nodes:
            state.update(node(state, rt))
            path.append(node.__name__)
            state["nodes"] = path
            if state.get("status"):
                break
        if route_only:
            require(not task.calls, "Unexpected routing invocation")
            return scope(state)
        require(path == run["nodes"][: len(path)], "Recorded routing mismatch")
        require(not task.calls, "Unexpected reader invocation")
        # Ledger.save consumes the current snapshot to register user aliases.
        # Restore the *recorded* memory changes, including the post-gather checks.
        snap.scope_decision = run["context"].get("scope_decision", {})
        snap.next_trail = run["context"].get("pending_scope", {})
    return task.ranking, used_ranker(task.trace), scope(state)


def records(path, limit):
    seen = set()
    with path.open("rb") as source:
        for raw in source:
            if not raw.endswith(b"\n"):
                break  # ignore an unfinished append from an ongoing evaluation
            row = json.loads(raw)
            key = row["id"]
            require(key not in seen, "Duplicate turn ID")
            seen.add(key)
            yield key, row["run"]
            if limit and len(seen) >= limit:
                break


def index_check(idx, reference):
    with reference.open("rb") as old:
        for doc, raw in zip(idx.docs, old, strict=True):
            require(doc == json.loads(raw), "Index documents differ from recorded arm")


def paired(store, path, target, limit, replay, no_intent):
    norank = Offline()
    norank.drop = "rank"
    counts = Counter()
    with target.open("x", encoding="utf-8") as out:
        for key, run in records(path, limit):
            counts["turns"] += 1
            if run is None:
                counts["without_recorded_run"] += 1
                result = dict(id=key, replay=None, no_ranker=None, used=None, verified=False)
            else:
                observed = run["ranking"]
                used = used_ranker(run["trace"])
                counts["ranker_calls"] += used
                counts["entity_hint_turns"] += any(
                    event.get("tool") == "条件实体" for event in run["trace"]
                )
                slots = run["context"].get("slots", {})
                counts["stored_actor_turns"] += bool(slots.get("actor"))
                counts["stored_condition_turns"] += bool(slots.get("conditions"))
                counts["ranked_turns"] += bool(observed)
                if no_intent:
                    # Disposable snapshot, never the one used to commit real memory.
                    with patch.object(store.intents, "predict", lambda _: Decision()):
                        counterfactual = retrieve(store, run, norank, route_only=True)
                without, unexpected, current = retrieve(store, run, norank)
                require(not unexpected, "Ablated arm unexpectedly used ranker")
                # If the original never invoked the ranker, both arms must agree.
                if not used:
                    require(observed == without, "Unchanged route diverged")
                verified = False
                if replay is not None:
                    reproduced, touched, checked = retrieve(store, run, replay)
                    require(current == checked, "Ranker unexpectedly changed routing")
                    require(used == touched, "Ranker invocation differs")
                    verified = reproduced == observed
                    counts["full_replays"] += 1
                    counts["identical_replays"] += verified
                else:
                    reproduced = observed
                counts["changed"] += observed != without
                if used:
                    require(len(observed) == len(without) == 1, "Unexpected multi-pool ranking")
                    a, b = observed[0], without[0]
                    counts["different_top1"] += a[:1] != b[:1]
                    counts["different_top5_order"] += a[:5] != b[:5]
                    counts["different_top5_set"] += set(a[:5]) != set(b[:5])
                store.save(run)
                result = dict(
                    id=key, replay=reproduced, no_ranker=without, used=used, verified=verified
                )
                if no_intent:
                    result.update(original_scope=current, no_intent=counterfactual)
                    for key_name in ("project", "direct", "overview"):
                        counts["different_" + key_name] += (
                            current[key_name] != counterfactual[key_name]
                        )
            out.write(json.dumps(result, separators=(",", ":")) + "\n")
            if counts["turns"] % 100 == 0:
                out.flush()
    return dict(counts)


def experiment(args, temp):
    cache = temp / "cache"
    if args.cache:
        shutil.copytree(args.cache, cache)
    source, idx = library(
        temp / "index.sqlite3",
        args.docs,
        structure_model=args.models / "structure",
        entity_model=args.models / "condition",
        dense_path=args.dense_path,
        cache_dir=cache,
    )
    if args.index:
        index_check(idx, args.index)
    store = Store(source, idx, temp / "history.sqlite3")
    reasons = Counter(r["reason"] for r in idx.meta.values())
    summary = dict(
        documents=len(idx.catalog),
        rows=len(idx.meta),
        bio=sum(len(r.get("bio", ())) for r in idx.meta.values()),
        ner=sum(len(r.get("ner", ())) for r in idx.meta.values()),
        bio_title=reasons["bio.title"],
        bio_list=reasons["bio.list"],
        cache=idx.cache_stats,
        verify_ranker=args.verify_ranker,
        hierarchy=compare_hierarchy(idx, args.docs),
    )
    print(json.dumps(summary), flush=True)
    model = None
    if args.verify_ranker:
        from training.legacy import reranker_model
        from training.reranker import LocalReranker

        model = Offline()
        model.ranker = reranker_model(args.models / "rank", LocalReranker)
    try:
        summary.update(paired(store, args.runs, args.output, args.limit, model, args.no_intent))
    finally:
        if model:
            model.close()
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docs", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--dense-path", type=Path, required=True)
    parser.add_argument(
        "--cache", type=Path, help="optional cache, copied into a private directory"
    )
    parser.add_argument("--runs", type=Path, required=True, help="recorded full-arm JSONL")
    parser.add_argument(
        "--index", type=Path, help="check every mounted row against an index export"
    )
    parser.add_argument("--output", type=Path, required=True, help="new ranking-only JSONL")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--expected-turns", type=int, help="fail on an incomplete evaluation")
    parser.add_argument("--verify-ranker", action="store_true")
    parser.add_argument(
        "--no-intent",
        action="store_true",
        help="also compare routing with the local classifier disabled",
    )
    args = parser.parse_args()
    require(args.limit >= 0, "Expected a nonnegative limit")
    stats = args.output.with_suffix(".stats.json")
    require(not args.output.exists() and not stats.exists(), "Use a fresh output path")
    for key in list(os.environ):
        if key.startswith(("LANGCHAIN_", "LANGSMITH_", "OTEL_")):
            os.environ.pop(key, None)
    with TemporaryDirectory(prefix="ablation-") as temp:
        summary = experiment(args, Path(temp))
    stats.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary), flush=True)
    if args.expected_turns is not None:
        require(summary.get("turns", 0) == args.expected_turns, "Wrong turn count")
    if args.verify_ranker:
        require(summary.get("full_replays") == summary.get("identical_replays"), "Ranking mismatch")


if __name__ == "__main__":
    main()
