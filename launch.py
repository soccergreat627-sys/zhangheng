"""Start a single-user, loopback-only document workbench."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import webbrowser
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
DEFAULT_PORT = 16819


@contextmanager
def application(
    *,
    port=0,
    source=None,
    temporary=False,
    online=False,
    local_url=None,
    local_model=None,
    home=None,
    structure_model=None,
    entity_model=None,
    no_cache=False,
    dense_path="",
    reranker=None,
):
    # Keep provider credentials out of arguments, storage and the browser.
    local = local_url is not None or local_model is not None
    if online and local:
        raise ValueError("--online 与本地推理参数不能同时使用")
    key = os.environ.get("ZHIPU_API_KEY", "").strip() if online else ""
    if online and not key:
        raise ValueError("在线问答需要环境变量 ZHIPU_API_KEY")
    # Never inherit an external trace exporter from another LangGraph project.
    for name in list(os.environ):
        if name.startswith(("LANGCHAIN_", "LANGSMITH_", "OTEL_")):
            os.environ.pop(name, None)
    from engine.graph.runtime import Agent, Store
    from engine.models.reader import Live, Offline
    from engine.models.settings import Target
    from engine.workbench.notebook import EvidenceNotebook
    from public_ingest import library
    from zhangheng.web import server

    mode = "online" if online else "local" if local else "offline"
    if local:
        target = Target.loopback(local_url, local_model)
        if target.port == port:
            raise ValueError("请为工作台和本地模型设置不同端口")
        model = Live(target=target)
    elif online:
        model = Live(key)
    else:
        model = Offline()
    if reranker:
        from training.legacy import reranker_model
        from training.reranker import LocalReranker

        model.ranker = reranker_model(reranker, LocalReranker)

    with TemporaryDirectory(prefix="zhangheng-") as temp:
        snapshot = Path(temp)
        source_store, idx = library(
            snapshot / "index.sqlite3",
            source,
            structure_model=structure_model,
            entity_model=entity_model,
            dense_path=dense_path,
            cache_dir=None
            if temporary or no_cache
            else Path(home or Path.home() / ".zhangheng") / "cache",
        )
        # A different document, title, row order or split must not reuse old citation IDs.
        identity = json.dumps([idx.catalog, idx.revision], ensure_ascii=False, sort_keys=True)
        digest = sha256(identity.encode())
        for doc in idx.docs:
            digest.update(json.dumps(doc, ensure_ascii=False, sort_keys=True).encode())
            digest.update(b"\n")
        revision = digest.hexdigest()
        private = snapshot if temporary else (Path(home or Path.home() / ".zhangheng") / revision)
        if local:
            # Private local-model history must never be recalled after switching to cloud mode.
            private = private / "local-model"
        elif online:
            # Never inherit a local question in an external model request.
            private = private / "cloud"
        store = Store(source_store, idx, private / "history.sqlite3")
        notes = EvidenceNotebook(private / "evidence.sqlite3", idx.revision, store.library)
        bot = Agent(store, model)
        with server(bot, port) as srv:
            srv.snapshot = secrets.token_hex(16)
            srv.release = "7.0.0"
            srv.index = idx
            srv.library = store.library
            srv.notes = notes
            srv.catalog = idx.catalog
            srv.mode = mode
            srv.offline = mode == "offline"
            srv.model_name = "本地阅览模式" if srv.offline else model.target.model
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
    parser.add_argument(
        "--source", type=Path, help="本地 DOCX/TXT/PDF 文件或目录，默认使用虚构样例"
    )
    parser.add_argument("--home", type=Path, help="本机缓存、会话与笔记目录，不改变模型配置位置")
    parser.add_argument("--temporary", action="store_true", help="结束时丢弃本次会话和笔记")
    parser.add_argument(
        "--online", action="store_true", help="启用智谱 FlashX，问题、上下文和候选原文将离开本机"
    )
    parser.add_argument("--local-url", help="本机 OpenAI 兼容服务，例如 http://127.0.0.1:11434/v1")
    parser.add_argument("--local-model", help="本地服务返回的模型标识，须同时提供 --local-url")
    parser.add_argument(
        "--model-dir", type=Path, help="三模型目录，包含 structure、condition、rank"
    )
    parser.add_argument("--no-profile", action="store_true", help="忽略本机模型自动配置")
    parser.add_argument("--structure-model", type=Path, help="本地结构 BIO 模型")
    parser.add_argument("--entity-model", type=Path, help="本地条件实体 BIO 模型")
    parser.add_argument("--no-cache", action="store_true", help="本次跳过文档、词法特征和向量缓存")
    parser.add_argument("--dense-path", default="", help="本地 BGE ONNX 文件目录")
    parser.add_argument("--reranker", type=Path, help="本地证据重排模型")
    args = vars(parser.parse_args())
    no_open = args.pop("no_open")
    if not 0 <= args["port"] <= 65535:
        parser.error("端口超出范围")
    try:
        from zhangheng.profile import resolve_models

        args = resolve_models(args)
        with application(**args) as srv:
            components = [
                name
                for name, key in (
                    ("结构 BIO", "structure_model"),
                    ("条件 NER", "entity_model"),
                    ("Cross-Encoder", "reranker"),
                    ("BGE", "dense_path"),
                )
                if args.get(key)
            ]
            print("本地模型 · " + (" / ".join(components) or "未配置，使用词法检索"), flush=True)
            if srv.mode == "online":
                print(
                    "已启用在线问答。问题、必要的上文和候选原文将发给智谱，可能产生费用。仅使用获授权的公开材料。",
                    flush=True,
                )
            elif srv.mode == "local":
                print(
                    f"本机推理 · {srv.model_name} · {args['local_url']}。请确认该服务可信且不会外发。",
                    flush=True,
                )
            url = f"http://127.0.0.1:{srv.server_port}/"
            print(
                f"章衡 · {len(srv.catalog)} 份文件 · {len(srv.index.docs)} 个片段 · {url}",
                flush=True,
            )
            stats = srv.index.cache_stats
            if stats["enabled"]:
                print(
                    f"缓存复用 {stats['documents_reused']} 份，重新解析 {stats['documents_parsed']} 份。",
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
