"""Replay one locked arm. Requests contain only the user's wording, never the answer keys."""

import argparse
import csv
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import random
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from uuid import uuid4

from launch import application
from .restore_cases import rebuild, verify
from engine.models.settings import GLMError, MODEL
from engine.models.transport import Transport


def write_json(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def session_order(question_file, arm):
    sessions = defaultdict(list)
    for line in question_file.read_text(encoding="utf8").splitlines():
        row = json.loads(line)
        session = sessions[row["session"]]
        assert len(session) + 1 == row["turn"]
        session.append((row["id"], row["question"]))
    items = list(sessions.values())
    random.Random(78901).shuffle(items)
    return items[:: 1 if arm == "base" else -1]


def replay(app, arm, out, key, workers=2):
    assert app.mode == "online" and app.model_name == MODEL
    sessions = session_order(out / "questions.jsonl", arm)
    (out / f"{arm}.catalog.json").write_text(write_json(app.catalog), encoding="utf8")
    (out / f"{arm}.index.jsonl").write_text(
        "".join(write_json(x) + "\n" for x in app.index.docs), encoding="utf8"
    )
    meta = app.index.meta
    stats = dict(docs=len(app.catalog), rows=len(meta), cache=app.index.cache_stats)
    for k in ("ner", "bio"):
        spans = [span for row in meta.values() for span in row.get(k, ())]
        assert all(isinstance(s[0], str) and isinstance(s[1], int) and s[1] < s[2] for s in spans)
        stats[k] = len(spans)
    print("Ready", arm, stats, len(sessions), flush=True)
    (out / f"{arm}.stats.json").write_text(write_json(stats), encoding="utf8")
    journal = out / f"{arm}.jsonl"
    lock = threading.Lock()
    local = threading.local()
    count = 0
    calls = 0
    failures = 0
    done = {}
    if journal.is_file():
        with journal.open(encoding="utf8") as inp:
            for line in inp:
                row = json.loads(line)
                assert row["id"] not in done
                done[row["id"]] = row

    def send(body):
        local.shown.append(json.loads(body)["messages"][1]["content"])
        digest = sha256(body).hexdigest()
        for i in range(4):
            try:
                start = time.perf_counter()
                raw = local.client.send(body)
                break
            except GLMError as e:
                if "HTTP 429" not in str(e) and "HTTP 503" not in str(e):
                    local.errors.append("transport")
                    raise
                local.errors.append("429" if "429" in str(e) else "503")
                if i == 3:
                    raise
                time.sleep(2**i)
        response = json.loads(raw)
        local.receipts.append(
            dict(
                request=digest,
                response=sha256(raw).hexdigest(),
                model=response.get("model"),
                usage=response.get("usage"),
                ms=round(1000 * (time.perf_counter() - start), 2),
            )
        )
        return raw

    app.agent.model._send = send

    def play(items):
        nonlocal count, calls, failures
        sid = uuid4().hex
        local.client = Transport(key)
        try:
            for item_id, question in items:
                if item_id in done:
                    record = done[item_id]
                    if record["run"]:
                        sid = record["run"]["session_id"]
                        assert record["run"]["question"] == question
                    continue
                local.shown = []
                local.errors = []
                local.receipts = []
                start = time.perf_counter()
                error = ""
                try:
                    run = app.agent.ask(question, session_id=sid)
                except Exception as exc:
                    run = None
                    error = type(exc).__name__
                elapsed = round((time.perf_counter() - start) * 1000, 2)
                row = dict(
                    id=item_id,
                    run=run,
                    wall_ms=elapsed,
                    error=error,
                    shown=local.shown,
                    receipts=local.receipts,
                    network=local.errors,
                )
                with lock:
                    log.write(write_json(row) + "\n")
                    log.flush()
                    count += 1
                    calls += len(local.receipts)
                    failures += bool(error or len(local.shown) != len(local.receipts))
                    if count % 10 == 0 or count == 1:
                        progress = (len(done) + count, calls, failures)
                        print(arm, progress, flush=True)
                        (out / f"{arm}.progress").write_text(str(progress))
                    if failures >= 5 and failures > count * 0.05:
                        raise RuntimeError("Stopping after repeated errors")
        finally:
            local.client.close()

    with journal.open("a", encoding="utf8") as log, ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(play, sessions))
    assert count + len(done) == sum(map(len, sessions))
    print("Complete", arm, count, calls, failures)


MANIFEST = "e55c58c3146379936e763200f5485c802a36cc496d39f88b3913e18b65a8c11e"


def stage_public_inputs(source, destination, out, confirm=False, scope=False):
    """Only stage the verified files. Ignore unrelated local documents, including symlinks."""
    manifest = Path(__file__).resolve().parents[1] / "gazette" / "manifest.csv"
    if scope:
        from .scope.restore_cases import rebuild as build
        from benchmark.gazette.restore import SCOPE_SHA256

        manifest = manifest.parent / "scope" / "manifest.csv"
        checksum = SCOPE_SHA256
    elif confirm:
        from .confirm.restore_cases import rebuild as build
        from benchmark.gazette.restore import CONFIRM_SHA256

        manifest = manifest.parent / "confirm" / "manifest.csv"
        checksum = CONFIRM_SHA256
    else:
        build = rebuild
        checksum = MANIFEST
    data = verify(manifest.read_bytes(), checksum, "manifest.csv")
    for record in csv.DictReader(data.decode("utf-8-sig").splitlines()):
        name = record["filename"]
        path = source / name
        if Path(name).name != name or path.is_symlink() or not path.is_file():
            raise ValueError("Missing or unsafe input file")
        with (destination / name).open("xb") as output:
            output.write(verify(path.read_bytes(), record["sha256"], record["id"]))
    locked = build(manifest, destination)
    if locked != (out / "questions.jsonl").read_bytes():
        raise ValueError("Run restore_cases before replay")


def main():
    parser = argparse.ArgumentParser(
        description="仅回放固定题集。--online 向智谱发送公开原文及问题，可能计费。"
    )
    parser.add_argument("arm", choices=("base", "new"))
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--dense-path", required=True)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--workers", type=int, choices=(1, 2), default=2)
    parser.add_argument("--online", action="store_true")
    parser.add_argument("--confirm", action="store_true", help="第二轮独立公报和问题集")
    parser.add_argument("--scope", action="store_true", help="第三批文件范围验证")
    args = parser.parse_args()
    if args.scope and args.confirm:
        parser.error("一次仅可选择一批")
    import launch

    has_intent = (Path(launch.__file__).parent / "engine/routing/intent.py").exists()
    if has_intent != (args.arm == "new"):
        parser.error("Run base from commit 547add9 and new from the release worktree")
    if has_intent:
        from engine.evidence import anchors

        if (
            args.scope
            and not (Path(launch.__file__).parent / "engine/routing/addresses.py").exists()
        ):
            parser.error("Use release 2d0dd87 or later for --scope")
        if hasattr(anchors, "bind_proposals") != (args.confirm or args.scope):
            parser.error("First arm requires 9ca151d. Use --confirm for the release.")
    if (args.arm == "new") != bool(args.model_dir):
        parser.error("Only the new arm requires --model-dir")
    if (args.out / f"{args.arm}.jsonl").exists():
        parser.error("Use a fresh output directory for each experiment")
    if args.online and not os.environ.get("ZHIPU_API_KEY", "").strip():
        parser.error("Missing ZHIPU_API_KEY")
    kwargs = dict(
        home=args.out / "storage" / args.arm, dense_path=args.dense_path, online=args.online
    )
    if args.model_dir:
        kwargs.update(
            structure_model=args.model_dir / "structure",
            entity_model=args.model_dir / "condition",
            reranker=args.model_dir / "rank",
        )
    with TemporaryDirectory(prefix="public-docs-") as tmp:
        stage_public_inputs(args.source, Path(tmp), args.out, args.confirm, args.scope)
        with application(source=Path(tmp), **kwargs) as app:
            if args.online:
                replay(app, args.arm, args.out, os.environ["ZHIPU_API_KEY"].strip(), args.workers)
            else:
                print(
                    "Offline preflight",
                    len(app.catalog),
                    len(app.index.docs),
                    app.index.cache_stats,
                )


if __name__ == "__main__":
    main()
