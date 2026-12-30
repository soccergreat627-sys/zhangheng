"""Start a single-user, loopback-only document workbench."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
import os
import secrets
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import webbrowser

ROOT = Path(__file__).resolve().parent
DEFAULT_PORT = 16819


@contextmanager
def application(
    *,
    port=0,
    source=None,
    temporary=False,
    online=False,
    home=None,
    structure_model=None,
    entity_model=None,
    dense_path="",
    reranker=None,
):
    # Keep provider credentials out of arguments, storage and the browser.
    key = os.environ.get("ZHIPU_API_KEY", "").strip() if online else ""
    if online and not key:
        raise ValueError("在线问答需要环境变量 ZHIPU_API_KEY")
    # Never inherit an external trace exporter from another LangGraph project.
    for name in list(os.environ):
        if name.startswith(("LANGCHAIN_", "LANGSMITH_", "OTEL_")):
            os.environ.pop(name, None)
    if str(ROOT / "engine") not in sys.path:
        sys.path.insert(0, str(ROOT / "engine"))
    from public_ingest import library
    from agent682 import Agent, Store
    from reader67 import Live, Offline
    from tools682 import Notebook682
    from zhangheng.web import server

    model = Live(key) if online else Offline()
    if reranker:
        from training.reranker import LocalReranker

        model.ranker = LocalReranker(reranker)

    with TemporaryDirectory(prefix="zhangheng-") as temp:
        snapshot = Path(temp)
        source_store, idx = library(
            snapshot / "index.sqlite3",
            source,
            structure_model=structure_model,
            entity_model=entity_model,
            dense_path=dense_path,
        )
        # A different document, title, row order or split must not reuse old citation IDs.
        identity = json.dumps([idx.catalog, idx.revision], ensure_ascii=False, sort_keys=True)
        digest = sha256(identity.encode())
        for doc in idx.docs:
            digest.update(json.dumps(doc, ensure_ascii=False, sort_keys=True).encode())
            digest.update(b"\n")
        revision = digest.hexdigest()
        private = snapshot if temporary else (Path(home or Path.home() / ".zhangheng") / revision)
        store = Store(source_store, idx, private / "history.sqlite3")
        notes = Notebook682(private / "evidence.sqlite3", idx.revision, store.library682)
        bot = Agent(store, model)
        with server(bot, port) as srv:
            srv.snapshot = secrets.token_hex(16)
            srv.release = "6.8.2"
            srv.view62 = idx
            srv.library64 = store.library682
            srv.notes = notes
            srv.catalog = idx.catalog
            srv.offline = not online
            srv.demo = source is None
            srv.temporary = temporary
            try:
                yield srv
            finally:
                model.close()
                notes.close()


def main():
    parser = argparse.ArgumentParser(description="章衡 · 长文档研读工作台")
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help="本机监听端口，0 表示自动选择"
    )
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--source", type=Path, help="本地 DOCX/TXT 文件或目录，默认使用虚构样例")
    parser.add_argument("--temporary", action="store_true", help="结束时丢弃本次会话和笔记")
    parser.add_argument(
        "--online", action="store_true", help="启用智谱 FlashX，问题、上下文和候选原文将离开本机"
    )
    parser.add_argument("--structure-model", type=Path, help="本地结构 BIO 模型")
    parser.add_argument("--entity-model", type=Path, help="本地条件实体 BIO 模型")
    parser.add_argument("--dense-path", default="", help="本地 BGE ONNX 文件目录")
    parser.add_argument("--reranker", type=Path, help="本地证据重排模型")
    args = vars(parser.parse_args())
    no_open = args.pop("no_open")
    if not 0 <= args["port"] <= 65535:
        parser.error("端口超出范围")
    if args["online"]:
        print(
            "已启用在线问答。问题、必要的上文和候选原文将发给智谱，可能产生费用。仅使用获授权的公开材料。",
            flush=True,
        )
    try:
        with application(**args) as srv:
            url = f"http://127.0.0.1:{srv.server_port}/"
            print(
                f"章衡 · {len(srv.catalog)} 份文件 · {len(srv.view62.docs)} 个片段 · {url}",
                flush=True,
            )
            print("按 Ctrl+C 退出。", flush=True)
            if not no_open:
                webbrowser.open(url)
            srv.serve_forever()
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
