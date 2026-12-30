"Local, bounded readers for Chinese tender documents and legal articles.\n\nThe parser does not open file paths, dereference relationships or execute Word.\nOnly source structure and literal text are returned. No model is required."

from __future__ import annotations

import io
import json
import re
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import PureWindowsPath
from xml.etree import ElementTree as ET

MAX_BYTES = 32 * 1024**2

MAX_CHARS = 640

_MAX_BLOCKS = 40_000

_MAX_COLUMNS = 256

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

_STRICT_W = b"http://purl.oclc.org/ooxml/wordprocessingml/main"

_CN = r"[零〇一二三四五六七八九十百千万两0-9０-９]{1,16}"

_ARTICLE = re.compile(rf"^(第\s*{_CN}\s*条(?:之{_CN})?)(?!第{_CN}[款项])")

_SECTION = re.compile(rf"^第\s*{_CN}\s*(分编|编|章|节|部分|篇)")

_BULLETS = (
    (re.compile(rf"^{_CN}、"), 24),
    (re.compile(r"^[（(][一二三四五六七八九十百]{1,6}[）)]"), 25),
    (re.compile(r"^\d{1,3}[.．](?!\d)"), 26),
    (re.compile(r"^[（(]\d{1,3}[）)]"), 27),
)

_PAGE = re.compile(r"^(?:[-—–]\s*\d+\s*[-—–]|第\s*\d+\s*页(?:\s*共\s*\d+\s*页)?)$")

_LEADERS = re.compile(r"(?:\.{3,}|…{2,}|·{3,}|\t)\s*\d+\s*$")

_RELATED = re.compile(r"^(?:法律法规|司法案例|法学期刊|法宝律师|专题参考)\s+.*[（(]\d+[）)]")

_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


@dataclass(frozen=True)
class _Block:
    text: str
    locator: str
    level: int | None = None
    table: bool = False
    caption: str = ""


def _flat(s: str) -> str:
    return " ".join(s.split())


def _chunks(s: str) -> Iterator[str]:
    """Prefer sentence boundaries. Never overlap or discard non-whitespace text."""
    start = 0
    while len(s) - start > MAX_CHARS:
        end = start + MAX_CHARS
        lower = start + MAX_CHARS // 2
        stop = max(s.rfind(c, lower, end) for c in "。！？；\n")
        if stop >= lower:
            end = stop + 1
        yield s[start:end]
        start = end
    if start < len(s):
        yield s[start:]


def _parts(title: str, text: str, locator: str, kind: str, **extra) -> Iterator[dict]:
    if len(title) > 2048:
        raise ValueError("标题路径过长，请拆分文档")
    split = len(text) > MAX_CHARS
    for i, segment in enumerate(_chunks(text), 1):
        if segment.strip():
            yield dict(
                title=title or "正文",
                text=segment.strip(),
                kind=kind,
                locator=locator + (f"·分块{i}" if split else ""),
                **extra,
            )


def _level(s: str, in_article: bool) -> int | None:
    if len(s) > 90 or re.search(r"[。；！？：:;!?]", s):
        return None
    section = _SECTION.match(s)
    if section:
        return {"篇": 19, "部分": 19, "编": 20, "分编": 21, "章": 22, "节": 23}[section[1]]
    if s.replace(" ", "") == "附则":
        return 22
    # Item lists inside an article belong to it, even if they look like headings.
    if not in_article:
        decimal = re.match(r"^(\d{1,3}(?:[.．]\d{1,3}){1,6})(?:\s+|(?=[\u4e00-\u9fff]))", s)
        if decimal:
            return 26 + len(re.findall(r"[.．]", decimal[1]))
        for pattern, level in _BULLETS:
            if pattern.match(s):
                return level
    return None


def _structure(blocks: Iterable[_Block]) -> Iterator[dict]:
    headings: list[tuple[int, str]] = []
    article = ""
    body: list[str] = []
    first = last = ""
    seen_sidebar = False
    in_contents = False

    def path(*suffix: str) -> str:
        return " / ".join(s for s in [*(h for _, h in headings), *suffix] if s)

    def flush() -> Iterator[dict]:
        if body:
            loc = first if first == last else f"{first}至{last}"
            yield from _parts(path(article), "\n".join(body), loc, "article")
            body.clear()

    for index, b in enumerate(blocks):
        if index >= _MAX_BLOCKS:
            raise ValueError("段落或表格行数超过上限")
        raw = b.text.strip()
        if not raw:
            continue
        if b.table:
            yield from flush()
            yield from _parts(path(article, b.caption), raw, b.locator, "table")
            continue

        s = _flat(raw)
        if s.replace(" ", "") == "目录":
            in_contents = True
            continue
        if _PAGE.fullmatch(s) or _LEADERS.search(raw[-160:]):
            continue
        # Some exports flatten the whole table of contents into one paragraph.
        if in_contents and _SECTION.match(s) and re.search(rf"第{_CN}(?:章|节|编)", s[1:]):
            continue
        in_contents = False
        if s == "法宝联想":
            seen_sidebar = True
            continue
        if seen_sidebar:
            if s == "背景资料":
                break
            if _RELATED.match(s):
                continue

        match = _ARTICLE.match(s)
        if match:
            yield from flush()
            article = match[1].replace(" ", "")
        else:
            level = b.level if b.level is not None else _level(s, bool(article))
            if level is not None:
                yield from flush()
                article = ""
                while headings and headings[-1][0] >= level:
                    headings.pop()
                headings.append((level, s))
                continue
        if article:
            if not body:
                first = b.locator
            body.append(s)
            last = b.locator
        else:
            yield from _parts(path(), s, b.locator, "text")
    yield from flush()


def _rows(rows: list[tuple[str, list[str]]], header: bool = True) -> Iterator[_Block]:
    rows = [(loc, cells) for loc, cells in rows if any(cells)]
    if not rows:
        return
    caption = ""
    if len(rows) > 1 and len(rows[0][1]) == 1 and len(rows[1][1]) > 1:
        caption = rows.pop(0)[1][0]
    keys = rows.pop(0)[1] if header and len(rows) > 1 else []
    if sum(map(len, keys)) > 4096 or len(caption) > 256:
        raise ValueError("表格标题过长")
    for loc, cells in rows:
        fields = []
        for i, value in enumerate(cells):
            key = keys[i] if i < len(keys) and keys[i] else f"列{i + 1}"
            if value:
                fields.append(f"{key}：{value}")
        if fields:
            yield _Block("｜".join(fields), loc, table=True, caption=caption)


def _pipe_cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith(r"\|"):
        s = s[:-1]
    cells = re.split(r"(?<!\\)\|", s, maxsplit=_MAX_COLUMNS)
    if len(cells) > _MAX_COLUMNS:
        raise ValueError("表格列数超过上限")
    return [c.strip().replace(r"\|", "|") for c in cells]


def _plain(data: str, markdown: bool) -> Iterator[_Block]:
    lines = data.splitlines()
    if len(lines) > _MAX_BLOCKS:
        raise ValueError("文本行数超过上限")
    i = number = 0
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        if not line:
            continue
        if markdown and "|" in line and i < len(lines) and "-" in lines[i] and "|" in lines[i]:
            delim = _pipe_cells(lines[i])
            cells = _pipe_cells(line)
            if len(cells) == len(delim) and all(re.fullmatch(r":?-{2,}:?", c) for c in delim):
                number += 1
                rows = [(f"表{number}行1（第{i}行）", cells)]
                i += 1
                while i < len(lines) and "|" in lines[i]:
                    loc = f"表{number}行{len(rows) + 1}（第{i + 1}行）"
                    rows.append((loc, _pipe_cells(lines[i])))
                    i += 1
                yield from _rows(rows)
                continue
        heading = re.fullmatch(r"(#{1,6})\s+(.+)", line) if markdown else None
        if heading:
            yield _Block(heading[2].rstrip("#").rstrip(), f"第{i}行", len(heading[1]))
        else:
            yield _Block(line, f"第{i}行")


class _SafeTree(ET.TreeBuilder):
    """Reject DTDs before entity expansion, and cap XML objects and nesting."""

    def __init__(self):
        super().__init__()
        self.depth = self.count = 0

    def doctype(self, *args):
        raise ValueError("DOCX 不允许 XML DTD")

    def start(self, tag, attrs):
        self.count += 1
        self.depth += 1
        if self.depth > 96 or self.count > 900_000:
            raise ValueError("DOCX 结构过于复杂")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _xml(z: zipfile.ZipFile, name: str, limit: int) -> ET.Element:
    item = z.getinfo(name)
    if (
        item.file_size > limit
        or item.file_size > 250 * max(item.compress_size, 1)
        or item.flag_bits & 1
        or item.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)
    ):
        raise ValueError("DOCX 内部文件过大、压缩比异常或已加密")
    with z.open(item) as stream:
        payload = stream.read(limit + 1)
    if len(payload) > limit:
        raise ValueError("DOCX 解压后超过上限")
    payload = payload.replace(_STRICT_W, _W[1:-1].encode())
    return ET.fromstring(payload, parser=ET.XMLParser(target=_SafeTree()))


def _val(el: ET.Element, *path: str) -> str:
    field = el.find("/".join(_W + key for key in path))
    return "" if field is None else field.get(_W + "val", "")


def _level_style(name: str, outline: str) -> int | None:
    if outline in "012345678" and len(outline) == 1:
        return int(outline) + 1
    m = re.fullmatch(r"(?:heading|标题)\s*([1-9])", name, re.IGNORECASE)
    return int(m[1]) if m else None


def _word_text(node: ET.Element) -> str:
    out = []
    for child in node:
        if child.tag == _W + "t":
            out.append(child.text or "")
        elif child.tag in {_W + "tab", _W + "br", _W + "cr"}:
            out.append("\t" if child.tag == _W + "tab" else " ")
        elif child.tag not in {_W + "del", _W + "moveFrom", _W + "pPr", _W + "rPr"}:
            out.append(_word_text(child))
    return "".join(out)


def _word_table(node: ET.Element, number: int) -> Iterator[_Block]:
    rows = []
    header = False
    prev = []
    for n, tr in enumerate(node.findall(_W + "tr"), 1):
        if n == 1:
            marker = tr.find(_W + "trPr/" + _W + "tblHeader")
            header = marker is not None and marker.get(_W + "val", "1") not in {"0", "false", "off"}
        fields = []
        for tc in tr.findall(_W + "tc"):
            text = _flat(" ".join(_word_text(p) for p in tc.iter(_W + "p")))
            merge = tc.find(_W + "tcPr/" + _W + "vMerge")
            if not text and merge is not None and len(fields) < len(prev):
                if merge.get(_W + "val", "continue") == "continue":
                    text = prev[len(fields)]
            span = int(_val(tc, "tcPr", "gridSpan") or "1")
            if span < 1 or len(fields) + span > _MAX_COLUMNS:
                raise ValueError("表格列数或合并范围异常")
            fields.append(text)
            if len(rows) == 0:
                fields.extend([text] * (span - 1))
            else:
                fields.extend([""] * (span - 1))
        if len(fields) > 1 and len(set(fields)) == 1 and len(tr.findall(_W + "tc")) == 1:
            fields = fields[:1]
        prev = fields
        rows.append((f"表{number}行{n}", fields))
    # A two-column key/value table may have no header. Do not treat a price or
    # date in the first row as the column label for all subsequent rows.
    if rows and not header:
        first = rows[0][1]
        if len(first) == 1 and len(rows) > 1:
            first = rows[1][1]
        header = all(len(c) < 48 and not re.search(r"\d|[。！？；]", c) for c in first)
    yield from _rows(rows, header)


def _items(node: ET.Element) -> Iterator[ET.Element]:
    for child in node:
        if child.tag in {_W + "p", _W + "tbl"}:
            yield child
        elif child.tag in {_W + "sdt", _W + "sdtContent", _W + "customXml", _W + "ins"}:
            yield from _items(child)


def _word(data: bytes) -> Iterator[_Block]:
    styles: dict[str, tuple[str, str]] = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        if len(names) > 4096 or len(names) != len(set(names)):
            raise ValueError("DOCX 内部文件过多或重名")
        if "word/styles.xml" in names:
            for sty in _xml(z, "word/styles.xml", 2 * 1024**2).findall(_W + "style"):
                name = _val(sty, "name")
                outline = _val(sty, "pPr", "outlineLvl")
                styles[sty.get(_W + "styleId", "")] = (name, outline)
        body = _xml(z, "word/document.xml", MAX_BYTES).find(_W + "body")
    if body is None:
        raise ValueError("DOCX 缺少正文")
    para = table = 0
    for el in _items(body):
        if el.tag == _W + "tbl":
            table += 1
            yield from _word_table(el, table)
            continue
        para += 1
        key = _val(el, "pPr", "pStyle")
        name, outline = styles.get(key, (key, ""))
        if re.match(r"^(?:toc|目录)(?:\s*\d+|\s*heading)?$", name, re.IGNORECASE):
            continue
        level = _level_style(name, _val(el, "pPr", "outlineLvl") or outline)
        yield _Block(_word_text(el), f"第{para}段", level)


def _jsonl(data: str) -> Iterator[dict]:
    for i, line in enumerate(io.StringIO(data), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            content = row["content"]
            meta = row.get("metadata", {})
            source = meta.get("source_file", "")
            title = meta.get("original_title") or "正文"
            if not all(isinstance(s, str) for s in (source, title, content)):
                raise ValueError
            source = PureWindowsPath(source).name
            if len(source) > 255 or not content.strip():
                raise ValueError
            for value in (source, title, content):
                value.encode("utf-8")  # Reject unpaired surrogate escapes.
                if _INVALID.search(value):
                    raise ValueError
        except (AttributeError, TypeError, ValueError, KeyError, RecursionError) as exc:
            raise ValueError(f"JSONL 第{i}行字段或编码错误") from exc
        kind = meta.get("kind", "text")
        original = meta.get("locator", "")
        if (
            kind not in ("article", "table", "text")
            or not isinstance(original, str)
            or len(original) > 512
            or any(ord(ch) < 32 for ch in original)
        ):
            raise ValueError(f"JSONL 第{i}行原始位置或类型无效")
        loc = original.strip() or f"第{i}行"
        loc.encode("utf-8")
        loc += f"（{source}）" if source else ""
        yield from _parts(_flat(title), content, loc, kind, source_file=source)


def parse(name: str, data: bytes) -> list[dict]:
    """Parse a single file or reject it atomically with a ValueError."""
    if not isinstance(name, str) or not isinstance(data, bytes) or not data:
        raise ValueError("文件为空或类型错误")
    if len(data) > MAX_BYTES:
        raise ValueError("文件超过 32 MiB 上限")
    suffix = PureWindowsPath(name).suffix.lower()
    if suffix == ".doc":
        raise ValueError("旧版 .doc 请使用 Word 或 LibreOffice 另存为 .docx 后再导入")
    if suffix not in {".docx", ".md", ".txt", ".jsonl"}:
        raise ValueError("支持 DOCX、Markdown (.md)、TXT 和 JSONL")
    try:
        if suffix == ".docx":
            stream = _structure(_word(data))
        else:
            decoded = data.decode("utf-8-sig")
            if (
                _INVALID.search(decoded)
                or max(decoded.count("\n"), decoded.count("\r")) > _MAX_BLOCKS
            ):
                raise ValueError("文本含非法控制字符或行数超过上限")
            stream = (
                _jsonl(decoded)
                if suffix == ".jsonl"
                else _structure(_plain(decoded, suffix == ".md"))
            )
        result = []
        chars = 0
        for part in stream:
            chars += len(part["text"]) + len(part["title"])
            if chars > 8 * 1024**2 or len(result) >= _MAX_BLOCKS:
                raise ValueError("解析结果过多，请拆分文档")
            result.append(part)
    except UnicodeError as exc:
        raise ValueError("文件编码错误，文本请保存为 UTF-8") from exc
    except ValueError:
        raise
    except Exception as exc:
        # Bad ZIP, malformed XML, unsupported encodings and truncated streams.
        raise ValueError("无法读取 DOCX，请检查文件是否损坏或已加密") from exc
    if not result:
        raise ValueError("未找到可索引正文，请检查是否仅含标题或扫描图片")
    return result
