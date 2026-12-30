"""Recreate a fixed set of numbered articles from public State Council Gazette pages."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import re
import sys
import time
from pathlib import Path


MANIFEST = Path(__file__).with_name("manifest.csv")
CSV_SHA256 = "e55c58c3146379936e763200f5485c802a36cc496d39f88b3913e18b65a8c11e"
SOURCE = re.compile(
    r"https://www\.gov\.cn/gongbao/[0-9]{4}/issue_[0-9]+/[0-9]{6}/content_[0-9]+\.html"
)
TITLE = re.compile(r"[一-鿿0-9a-zA-Z“”《》（）·、]{5,38}")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


CONFIRM_SHA256 = "31b9a26f94814f8be407c793bcd013547718bd3697a7524eb60b368a8e2bbad9"


SCOPE_SHA256 = "60253b0c98423912558ee5cf7db89f9e5a4a9465e035bc8ba58464a3e5fd237e"


def manifest(confirm=False, scope=False) -> dict[str, dict[str, str]]:
    path = MANIFEST.parent / "confirm" / MANIFEST.name if confirm else MANIFEST
    if scope:
        path = MANIFEST.parent / "scope" / MANIFEST.name
    data = path.read_bytes().replace(b"\r\n", b"\n")
    if digest(data) != (SCOPE_SHA256 if scope else CONFIRM_SHA256 if confirm else CSV_SHA256):
        raise ValueError("manifest.csv 校验失败，请检查是否下载完整")
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8"))))
    for row in rows:
        if not SOURCE.fullmatch(row["url"]):
            raise ValueError(f"{row['id']} 的访问地址无效")
        if not TITLE.fullmatch(row["title"]) or row["filename"] != row["title"] + ".txt":
            raise ValueError(f"{row['id']} 的文件名无效")
    return {row["id"]: row for row in rows}


def fetch(url: str) -> bytes:
    import requests

    if not SOURCE.fullmatch(url):
        raise ValueError("仅接受中国政府网公报正文地址")
    with requests.get(url, timeout=(8, 30), allow_redirects=False, stream=True) as response:
        if response.status_code != 200:
            raise ValueError(f"HTTP {response.status_code}")
        data = bytearray()
        for block in response.iter_content(chunk_size=65536):
            data.extend(block)
            if len(data) > 3_000_000:
                raise ValueError("页面超过 3 MB")
        return bytes(data)


def extract(data: bytes) -> bytes:
    from bs4 import BeautifulSoup

    doc = BeautifulSoup(data, "html.parser").select_one("#UCAP-CONTENT")
    if doc is None or doc.select_one("table") is not None:
        raise ValueError("公报正文结构变化")
    lines = []
    for paragraph in doc.select("p"):
        text = re.sub(r"\s+", " ", paragraph.get_text().replace("\u200b", "")).strip()
        if text:
            lines.append(text)
    first = next((i for i, line in enumerate(lines) if re.match(r"^第一条(?!第)", line)), None)
    if first is None:
        raise ValueError("未找到第一条")
    while first and re.match(r"^第[一二三四五六七八九十]+[章节编]", lines[first - 1]):
        first -= 1
    lines = lines[first:]
    last = next(
        (i for i, line in enumerate(lines) if i > 25 and re.match(r"^附[件表录]", line)), len(lines)
    )
    return ("\n".join(lines[:last]) + "\n").encode("utf-8")


def restore(row: dict[str, str], folder: Path, check: bool) -> str:
    target = folder / row["filename"]
    if target.is_symlink():
        raise ValueError("目标为符号链接")
    if target.exists() or check:
        if not target.is_file() or digest(target.read_bytes()) != row["sha256"]:
            raise ValueError("文件缺失或校验失败，已有文件保留")
        return "本地校验通过"

    time.sleep(0.5)
    data = fetch(row["url"])
    body = extract(data)
    if digest(body) != row["sha256"]:
        raise ValueError("正文与清单不一致，未写入")
    with target.open("xb") as output:
        output.write(body)
    if digest(data) != row["raw_sha256"]:
        return "网页字节有变，正文校验通过"
    return "网页与正文校验通过"


def main() -> int:
    parser = argparse.ArgumentParser(description="按冻结清单复原或校验《国务院公报》条文文本")
    parser.add_argument("folder", type=Path, help="指定专用输出目录")
    parser.add_argument("--ids", nargs="+", help="指定编号，默认选择全部")
    parser.add_argument("--check", action="store_true", help="只校验本地 TXT，不联网")
    parser.add_argument("--confirm", action="store_true", help="使用第二批 40 份材料")
    parser.add_argument("--scope", action="store_true", help="仅验证文件指代的 16 份材料")
    args = parser.parse_args()
    if args.scope and args.confirm:
        parser.error("一次仅可选择一批")
    rows = manifest(args.confirm, args.scope)
    ids = dict.fromkeys(args.ids or rows)
    if missing := set(ids) - rows.keys():
        parser.error("未知编号 " + ", ".join(sorted(missing)))
    if not args.check:
        args.folder.mkdir(parents=True, exist_ok=True)
    failed = 0
    for key in ids:
        try:
            print(key, restore(rows[key], args.folder, args.check), flush=True)
        except (OSError, ValueError, ImportError) as exc:
            print(key, str(exc), file=sys.stderr)
            failed += 1
    print(f"通过 {len(ids) - failed}/{len(ids)}")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
