"Offline DOCX to stable source records. Coordinates use normalized paragraph text."

import io
import re
import zipfile

from zhangheng.ingest import _W as W
from zhangheng.ingest import MAX_BYTES, _val, _xml


def clean(t):
    return re.sub(r"\s+", " ", t).strip()


def split(t):
    offset = 0
    while len(t) > 530:
        k = max(t.rfind(c, 0, 530) for c in "。！？；") + 1
        if k < 170:
            k = 530
        yield offset, t[:k].strip()
        offset += k + len(t[k:]) - len(t[k:].lstrip())
        t = t[k:].strip()
    if t:
        yield offset, t


def level(s):
    try:
        n = int(s)
        return n + 1 if 0 <= n < 9 else 0
    except (ValueError, TypeError):
        return 0


def strong(x):
    return any(b.get(W + "val", "1") not in ("false", "off", "0") for b in x.iter(W + "b"))


def prop(x, *keys):
    return _val(x, "pPr", *keys)


def opt(z, name):
    p = "word/" + name + ".xml"
    return _xml(z, p, MAX_BYTES) if p in z.namelist() else ()


def load_styles(z):
    styles = {}
    seeds = {}
    for x in opt(z, "styles"):
        if x.tag != W + "style":
            continue
        k = x.get(W + "styleId")
        seeds[k] = dict(
            name=_val(x, "name"),
            base=_val(x, "basedOn"),
            level=level(prop(x, "outlineLvl")),
            bold=strong(x),
            center=prop(x, "jc") == "center",
            num=prop(x, "numPr", "numId"),
            ilvl=prop(x, "numPr", "ilvl"),
        )
    for k, v in seeds.items():
        item = v.copy()
        seen = {k}
        while (b := item.pop("base", None)) in seeds and b not in seen:
            seen.add(b)
            for field, x in seeds[b].items():
                if not item.get(field):
                    item[field] = x
        item.pop("base", None)
        styles[k] = item
    return styles


def numbers(z):
    levels = {}
    ids = {}
    for x in opt(z, "numbering"):
        if x.tag == W + "abstractNum":
            for m in x.findall(W + "lvl"):
                levels[x.get(W + "abstractNumId"), m.get(W + "ilvl")] = (
                    _val(m, "lvlText"),
                    _val(m, "numFmt"),
                    _val(m, "start") or "1",
                )
        elif x.tag == W + "num":
            ids[x.get(W + "numId")] = _val(x, "abstractNumId")
    counts = {}

    def symbol(n, i):
        if n in ("", "0", None):
            return ""
        i = i or "0"
        if i not in "012345678" or len(i) != 1:
            return ""
        template, fmt, start = levels.get((ids.get(n), i), ("", "", "1"))
        if fmt == "bullet":
            return ""
        if not start.isdecimal() or len(start) > 6:
            start = "1"
        counts[n, i] = counts.get((n, i), int(start) - 1) + 1
        for j in range(int(i) + 1, 9):
            counts.pop((n, str(j)), None)
        for j in range(int(i) + 1):
            template = template.replace("%" + str(j + 1), str(counts.get((n, str(j)), 1)))
        return template[:28]

    return symbol


def parse(raw, *, coordinate_v1=False):
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError("DOCX 大小异常")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if len(z.infolist()) > 9000 or len(set(z.namelist())) != len(z.namelist()):
            raise ValueError("DOCX 目录异常")
        doc = _xml(z, "word/document.xml", MAX_BYTES)
        styles = load_styles(z)
        number = numbers(z)
    body = doc.find(W + "body")
    if body is None:
        raise ValueError("无正文")
    left_merges = {}
    cells = {}
    for ti, table in enumerate(body.iter(W + "tbl"), 1):
        merged = {}
        for ri, row in enumerate(table.findall(W + "tr"), 1):
            previous, merged = merged, {}
            skip = _val(row, "trPr", "gridBefore")
            col = 1 + int(skip) if skip.isdecimal() and len(skip) <= 4 else 1
            for cell in row.findall(W + "tc"):
                n = _val(cell, "tcPr", "gridSpan")
                width = max(1, min(256, int(n))) if n.isdecimal() and len(n) < 4 else 1
                merge = cell.find(W + "tcPr/" + W + "vMerge")
                origin = ri
                if merge is not None:
                    if merge.get(W + "val", "continue") == "continue":
                        origin = previous.get((col, width), ri)
                    merged[col, width] = origin
                    if col <= 2 and origin < ri:
                        left_merges.setdefault((ti, ri), []).append((origin, col))
                for px in cell.iter(W + "p"):
                    cells[px] = [ti, ri, col, width, origin]
                col += width
                if col > 2049:
                    raise ValueError("表格列过多")
    ignored = {
        p for k in ["del", "moveFrom"] for box in body.iter(W + k) for p in box.iter(W + "p")
    }
    removed = {node for k in ("del", "moveFrom") for box in body.iter(W + k) for node in box.iter()}

    def inline(p):
        stack = list(reversed(p))
        while stack:
            node = stack.pop()
            if node in removed or node.tag == W + "p":
                continue
            yield node
            stack.extend(reversed(node))

    out = []
    page_breaks = 0
    toc_field = False
    for pi, p in enumerate(body.iter(W + "p"), 1):
        if pi > 40000:
            raise ValueError("段数超限")
        if p in ignored:
            continue
        pieces = []
        tab = False
        flow = False
        # Legacy public line identifiers include nested textbox text. Keep only for frozen imports.
        for node in p.iter() if coordinate_v1 else inline(p):
            if node.tag == W + "t":
                pieces.append(node.text or "")
            if node.tag == W + "tab":
                tab = True
            if node.tag == W + "instrText" and re.search(r"\bTOC\b", node.text or ""):
                toc_field = True
            if node.tag == W + "fldChar" and node.get(W + "fldCharType") == "end":
                flow = True
        text = clean("".join(pieces))
        sid = prop(p, "pStyle")
        s = styles.get(sid, {})
        name = s.get("name") or sid
        style_level = level(prop(p, "outlineLvl")) or s.get("level", 0)
        h = re.fullmatch(r"(?:heading|标题)\s*([1-9])", name, re.I)
        if not style_level and h:
            style_level = int(h[1])
        sym = number(
            prop(p, "numPr", "numId") or s.get("num"), prop(p, "numPr", "ilvl") or s.get("ilvl")
        )
        toc = (
            toc_field
            or bool(re.match(r"(?:toc|目录)\s*\d", name, re.I))
            or (bool(re.search(r"(?:\.{3,}|…{2,}|·{3,})\s*\d+$", text)) and not p in cells)
        )
        if toc_field and flow:
            toc_field = False
        for off, part in split(text):
            row = dict(
                line=len(out) + 1,
                p=pi,
                start=off,
                end=off + len(part),
                text=part,
                cell=cells.get(p),
                style=name[:60],
                outline=style_level if off == 0 else 0,
                center=prop(p, "jc") == "center" or bool(s.get("center")),
                bold=strong(p) or bool(s.get("bold")),
                number=sym if not off else "",
                toc=toc,
                breaks_before=page_breaks,
                tab=tab,
            )
            if row["cell"]:
                table_no, row_no, col, _, _ = row["cell"]
                # Empty vMerge continuations have no text of their own. Retain a
                # pointer to the real row label, never duplicate its text or id.
                left = [(r, c) for r, c in left_merges.get((table_no, row_no), ()) if c < col]
                if left:
                    row["merged_left"] = left
            if text[off : off + len(part)] != part:
                raise ValueError("位置不匹配")
            out.append(row)
        page_breaks += sum(
            n.tag == W + "lastRenderedPageBreak"
            or n.tag == W + "br"
            and n.get(W + "type") == "page"
            for n in (p.iter() if coordinate_v1 else inline(p))
        )
    if not out:
        raise ValueError("空白材料")
    return out
