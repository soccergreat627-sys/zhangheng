"""Self-contained HTML and Word reports, rendered from the same ordered excerpt list."""

from datetime import datetime
from html import escape
from io import BytesIO
from itertools import groupby
from zipfile import ZIP_DEFLATED, ZipFile


def _order(item):
    row = item["row"]
    return (
        not item["topic"],
        item["topic"],
        row["doc"]["key"],
        row.get("position") or 0,
        row["id"],
    )


def _paragraphs(items, revision, query):
    docs = {i["row"]["doc"]["key"] for i in items}
    yield "Kicker", "章衡    /    证据笔记"
    yield "Title", "原文摘录与注释"
    yield (
        "Summary",
        (
            f"{len(items)} 条笔记    ·    {len(docs)} 份文档    ·    "
            f"{datetime.now().astimezone():%Y-%m-%d %H:%M %z}"
        ),
    )
    yield "Meta", "索引版本  " + revision
    if query:
        yield "Meta", "筛选词  " + query
    ordered = sorted(items, key=_order)
    for topic, notes in groupby(ordered, lambda i: i["topic"]):
        yield "Heading1", f"主题「{topic}」" if topic else "未分组"
        for key, group in groupby(notes, lambda i: i["row"]["doc"]["key"]):
            entries = list(group)
            doc = entries[0]["row"]["doc"]
            yield "Heading2", doc["title"]
            parts = [doc.get("group"), doc.get("code"), key]
            yield "Source", "来源    " + "   /   ".join(dict.fromkeys(p for p in parts if p))
            for item in entries:
                row = item["row"]
                place = [row.get("path"), row.get("article"), row.get("locator")]
                location = "   ›   ".join(dict.fromkeys(p for p in place if p))
                label = f"笔记 {item['id']:03d}    ·    原文片段 #{row['id']}"
                yield "Locator", f"{label}    |    {location}" if location else label
                yield "Quote", row["text"]
                if item["note"].strip():
                    yield "Annotation", "个人注释    " + item["note"]


_CSS = """
*{box-sizing:border-box}
body{background:#f3f5f4;color:#182d34;margin:0;font:16px/1.72 "Microsoft YaHei",sans-serif}
main{max-width:56rem;margin:36px auto;background:white;padding:clamp(20px,6vw,72px)}
h1,h2,h3,p,blockquote,aside{margin:0;overflow-wrap:anywhere;white-space:pre-wrap}
.Kicker,.Locator,.Heading1{color:#11635a;font-weight:700}
.Kicker{letter-spacing:.15em;font-size:.88rem}
.Title{font-size:2rem;margin:.3em 0}
.Summary,.Meta,.Source{color:#52626a;font-size:.9rem}
.Summary{margin-bottom:.3em;color:#25414a}
.Heading1{font-size:1.32rem;margin-top:2rem;padding-top:.68em;border-top:2px solid #25756b}
.Heading2{font-size:1.12rem;margin:.8em 0 .18em}
.Locator{margin:1.4em 0 .46em;font-size:.88rem}
.Quote{padding:.68rem 1rem;border-left:3px solid #267768;background:#f3f8f6;
 font:1.04rem/1.9 "SimSun",serif;color:#19312d}
.Annotation{color:#684624;font-size:.94rem;padding:.6rem 1rem;border-left:3px solid #c9944b;
 background:#fff9ef;margin-top:.46em}
@page{size:A4;margin:21mm}
@media print{body,main{background:white;margin:0;padding:0;font-size:11pt}
 h1,h2,h3,.Kicker,.Source,.Locator{break-after:avoid}
 blockquote,aside{orphans:3;widows:3}aside{break-inside:avoid}}
"""


def _html(paragraphs):
    tags = {
        "Title": "h1",
        "Heading1": "h2",
        "Heading2": "h3",
        "Quote": "blockquote",
        "Annotation": "aside",
    }
    body = []
    for style, text in paragraphs:
        tag = tags.get(style, "p")
        body.append(f'<{tag} class="{style}">{escape(text)}</{tag}>')
    page = (
        """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>章衡 · 原文摘录与注释</title><style>"""
        + _CSS
        + "</style></head><body><main>"
    )
    return (page + "\n".join(body) + "</main></body></html>").encode("utf-8")


_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_P = "http://schemas.openxmlformats.org/package/2006/relationships"
_T = "http://schemas.openxmlformats.org/package/2006/content-types"
_M = "application/vnd.openxmlformats-officedocument.wordprocessingml."


def _relationships(rows):
    parts = [
        f'<Relationship Id="rId{i}" Type="{_R}/{rel}" Target="{path}"/>'
        for i, (rel, path) in enumerate(rows, 1)
    ]
    return _XML + f'<Relationships xmlns="{_P}">' + "".join(parts) + "</Relationships>"


def _styles():
    styles = [_XML, f'<w:styles xmlns:w="{_W}">']
    # Sizes in half-points. Spacing and indentation in twips.
    for style, size, color, before, after, bold in [
        ("Normal", 22, "182D34", 0, 80, False),
        ("Kicker", 20, "11635A", 0, 70, True),
        ("Title", 40, "182D34", 0, 130, True),
        ("Summary", 22, "25414A", 0, 50, False),
        ("Meta", 18, "52626A", 0, 20, False),
        ("Heading1", 30, "11635A", 370, 100, True),
        ("Heading2", 25, "182D34", 190, 60, True),
        ("Source", 18, "52626A", 0, 30, False),
        ("Locator", 19, "11635A", 170, 80, True),
        ("Quote", 23, "19312D", 0, 100, False),
        ("Annotation", 21, "684624", 50, 100, False),
    ]:
        default = ' w:default="1"' if style == "Normal" else ""
        name = {"Heading1": "heading 1", "Heading2": "heading 2"}.get(style, style)
        styles += [
            f'<w:style w:type="paragraph" w:styleId="{style}"{default}>',
            f'<w:name w:val="{name}"/>',
            "<w:pPr>",
        ]
        if style in {"Kicker", "Title", "Heading1", "Heading2", "Source", "Locator"}:
            styles.append("<w:keepNext/>")
        styles.append("<w:widowControl/>")
        if style == "Heading1":
            styles.append(
                '<w:pBdr><w:top w:val="single" w:sz="9" w:space="7" w:color="267768"/></w:pBdr>'
            )
        if style in {"Quote", "Annotation"}:
            border, fill = ("267768", "F3F8F6") if style == "Quote" else ("C9944B", "FFF9EF")
            styles += [
                f'<w:pBdr><w:left w:val="single" w:sz="16" w:space="8" '
                f'w:color="{border}"/></w:pBdr>',
                f'<w:shd w:val="clear" w:fill="{fill}"/>',
            ]
        styles.append(
            f'<w:spacing w:before="{before}" w:after="{after}" w:line="340" w:lineRule="auto"/>'
        )
        if style in {"Quote", "Annotation"}:
            styles.append('<w:ind w:left="220" w:right="90"/>')
        if style in {"Heading1", "Heading2"}:
            styles.append(f'<w:outlineLvl w:val="{int(style[-1]) - 1}"/>')
        east_asia = "宋体" if style == "Quote" else "微软雅黑"
        styles += [
            "</w:pPr><w:rPr>",
            f'<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="{east_asia}"/>',
            "<w:b/>" if bold else "",
            f'<w:color w:val="{color}"/>',
            f'<w:sz w:val="{size}"/><w:lang w:val="en-US" w:eastAsia="zh-CN"/>',
            "</w:rPr></w:style>",
        ]
    return "".join(styles) + "</w:styles>"


def _run(text):
    # Escape the text first. All markup, relationships and field names are static.
    content = escape(text, quote=False).replace("\r\n", "\n").replace("\r", "\n")
    start = '<w:t xml:space="preserve">'
    content = content.replace("\n", "</w:t><w:br/>" + start)
    content = content.replace("\t", "</w:t><w:tab/>" + start)
    return f"<w:r>{start}{content}</w:t></w:r>"


def _docx(paragraphs):
    parts = [_XML, f'<w:document xmlns:w="{_W}" xmlns:r="{_R}"><w:body>']
    for style, text in paragraphs:
        parts += [f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>', _run(text), "</w:p>"]
    parts.append("""<w:sectPr><w:footerReference w:type="default" r:id="rId2"/>
<w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1200" w:right="1240" w:bottom="1300"
 w:left="1240" w:header="640" w:footer="640" w:gutter="0"/>
</w:sectPr></w:body></w:document>""")
    footer = (
        _XML + f'<w:ftr xmlns:w="{_W}"><w:p><w:pPr><w:pStyle w:val="Meta"/>'
        '<w:jc w:val="right"/></w:pPr>'
        + _run("章衡    /    证据笔记      ·      ")
        + '<w:fldSimple w:instr="PAGE"><w:r><w:t>1</w:t></w:r></w:fldSimple>'
        "</w:p></w:ftr>"
    )
    types = (
        _XML
        + f"""<Types xmlns="{_T}">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="{_M}document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="{_M}styles+xml"/>
<Override PartName="/word/footer1.xml" ContentType="{_M}footer+xml"/>
</Types>"""
    )
    out = BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", types)
        archive.writestr("_rels/.rels", _relationships([("officeDocument", "word/document.xml")]))
        archive.writestr(
            "word/_rels/document.xml.rels",
            _relationships([("styles", "styles.xml"), ("footer", "footer1.xml")]),
        )
        archive.writestr("word/document.xml", "".join(parts))
        archive.writestr("word/styles.xml", _styles())
        archive.writestr("word/footer1.xml", footer)
    return out.getvalue()


def render(fmt, items, revision, query):
    paragraphs = _paragraphs(items, revision, query)
    return _docx(paragraphs) if fmt == "docx" else _html(paragraphs)
