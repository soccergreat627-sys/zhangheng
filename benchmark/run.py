"""Replay fixed, fictional conversations against a separate local workbench."""

import argparse
import hashlib
import http.client
import json
import re
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from .cases import FIXTURES, LIVE, OFFLINE
from .grade import resolve, score, structure, summarize

ROOT = Path(__file__).resolve().parents[1] / "examples" / "documents"
MODEL = "glm-4-flashx-250414"


class LocalClient:
    """Use an explicit loopback address, no proxies, redirects or external endpoints."""

    def __init__(self, url, live=False):
        parsed = urlsplit(url)
        port = parsed.port
        if not port or url not in (f"http://127.0.0.1:{port}", f"http://127.0.0.1:{port}/"):
            raise ValueError("评测地址必须为 http://127.0.0.1:端口")
        self.port = port
        self.mode = "online" if live else "offline"
        self.snapshot = None

    def __call__(self, path, data=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=90)
        headers = {
            "Origin": f"http://127.0.0.1:{self.port}",
            "X-ZH-Client": "local",
            "Content-Type": "application/json",
            "X-ZH-Mode": self.mode,
        }
        if data is not None:
            if self.snapshot is None:
                raise ValueError("本次服务尚未通过快照检查")
            headers["X-ZH-Snapshot"] = self.snapshot
        try:
            body = json.dumps(data).encode() if data is not None else None
            conn.request("POST" if body else "GET", "/api/" + path, body=body, headers=headers)
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError(f"{path.split('?')[0]} 返回 HTTP {response.status}")
            result = json.loads(response.read(2_000_000))
            if path == "catalog":
                token = result.get("snapshot")
                if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{32}", token):
                    raise ValueError("缺少有效的服务快照")
                if self.snapshot is not None and self.snapshot != token:
                    raise ValueError("服务已重启，请重新运行评测")
                self.snapshot = token
            return result
        finally:
            conn.close()


def check_catalog(catalog, live):
    if catalog.get("temporary") is not True or catalog.get("demo") is not True:
        raise ValueError("请使用临时模式和项目自带的虚构样本启动独立测试服务")
    model = MODEL if live else "本地阅览模式"
    if catalog.get("mode") == "local":
        raise ValueError("本机推理服务不适用 FlashX 或离线阅览评测")
    if catalog.get("model") != model:
        raise ValueError(f"本轮要求服务端使用 {model}")
    docs = catalog["docs"]
    if len(docs) != len(FIXTURES) or {d["project"] for d in docs} != set(FIXTURES):
        raise ValueError("仅允许评测四份随附样例")
    for doc in docs:
        name = doc["project"]
        raw = (ROOT / (name + ".txt")).read_bytes()
        # Permit Git's CRLF conversion, but never send a modified corpus.
        expected = hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
        if expected != FIXTURES[name] or doc.get("raw_sha256") != hashlib.sha256(raw).hexdigest():
            raise ValueError("服务端或本地演示文件内容与原始样本不符，评测已停止")


def snapshot(api):
    rows = {}
    for name in FIXTURES:
        offset = 0
        while True:
            page = api("browse?" + urlencode({"key": name, "offset": offset}))
            for row in page["rows"]:
                if row["doc"]["key"] != name or row["id"] in rows:
                    raise ValueError("文档或片段编号冲突")
                rows[row["id"]] = row
            offset += len(page["rows"])
            if offset == page["total"]:
                break
            if offset > page["total"] or not page["rows"] or offset > 1000:
                raise ValueError("无法读取完整的演示文档")
    return rows


def replay(api, live=False):
    catalog = api("catalog")
    check_catalog(catalog, live)
    rows = snapshot(api)
    sources = {name: (ROOT / (name + ".txt")).read_text(encoding="utf8") for name in FIXTURES}
    indexed = structure(sources, rows)
    suite = LIVE if live else OFFLINE
    # Fail before any turn if row/cell metadata no longer matches the fixed cases.
    for turns in suite.values():
        for case in turns:
            resolve(case, rows)
    records = []
    for name, turns in suite.items():
        sid = uuid.uuid4().hex
        for n, case in enumerate(turns, 1):
            data = {"question": case.question, "session_id": sid, "expected_turn": n - 1}
            started = time.perf_counter()
            result = api("ask", data)
            elapsed = round(1000 * (time.perf_counter() - started), 2)
            if result["session_id"] != sid or result["context"]["turn"] != n:
                raise ValueError(f"{name}/{n} 会话或轮次错位")
            if not live and result["model_calls"]:
                raise ValueError("离线模式出现模型调用，停止评测")
            grade = score(case, result, rows)
            records.append({"case": f"{name}/{n}", "http_ms": elapsed, **grade})
    return {
        "mode": "live" if live else "offline",
        "model": catalog["model"],
        "summary": {"structure": indexed, **summarize(records)},
        "turns": records,
    }


def main():
    parser = argparse.ArgumentParser(description="回放随附的虚构制度对话，仅连接独立临时演示服务")
    parser.add_argument("--base-url", default="http://127.0.0.1:16819")
    parser.add_argument(
        "--live",
        action="store_true",
        help="改跑在线题组，服务端会将演示内容发送至智谱 FlashX，可能计费",
    )
    parser.add_argument("--out", type=Path, help="另存 JSON 结果，不能覆盖已有文件")
    args = parser.parse_args()
    if args.out and (args.out.exists() or not args.out.parent.is_dir()):
        parser.error("请指定已有目录中的新文件名")
    try:
        report = replay(LocalClient(args.base_url, live=args.live), args.live)
        if args.out:
            with args.out.open("x", encoding="utf-8") as file:
                json.dump(report, file, ensure_ascii=False, indent=2)
                file.write("\n")
    except (OSError, http.client.HTTPException, TypeError, ValueError, KeyError) as exc:
        print(f"评测未完成，不给出部分成绩。{exc}", file=sys.stderr)
        return 2
    summary = report["summary"]
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for row in report["turns"]:
        if not row["passed"]:
            print(row["case"], row["status"], ", ".join(row["failed_checks"]))
    indexed = all(x["matched"] == x["expected"] for x in summary["structure"].values())
    return 0 if indexed and summary["passed"] == summary["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
