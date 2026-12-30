"Hierarchy decisions are local to the original file. Never infer printed page numbers."

import re
from collections import defaultdict

from engine.documents.articles import ART, tag
from zhangheng.search import risky

NUM = r"[零〇一二三四五六七八九十百千万两0-9０-９]{1,14}"

SECTION = re.compile("^第(" + NUM + ")(分编|编|章|节|部分|篇)")

# Only a numbered subclause identifies a reference. A single following
# character can be the start of the provision's text after whitespace folding.
ARTICLE = re.compile(
    r"^[【\[]?第(" + NUM + r")条(?!(?:之" + NUM + r")?第" + NUM + r"[款项])(?:之(" + NUM + r"))?"
)

ANNEX = re.compile("^(?:附件|附录|附表)(?:" + NUM + "|[A-Z])?(?:[：:]|$|、|\\s)")

LIST = [
    re.compile(s)
    for s in [
        r"^[一二三四五六七八九十百]{1,4}、",
        r"^[（(][一二三四五六七八九十百]{1,4}[）)]",
        r"^\d{1,3}[.．、](?!\d)",
        r"^[（(]\d{1,3}[）)]",
    ]
]

PAGE = re.compile(r"^(?:[-—–]\s*\d+\s*[-—–]|第\s*\d+\s*页(?:\s*共\s*\d+\s*页)?)$")


def compact(x):
    return "".join(x.split())


def identity(t):
    return re.sub(r"[.．…·。\s]", "", t)


def hint(row):
    tags = row.get("bio", [])
    title = [(b - a, c) for k, a, b, c in tags if k == "TITLE"]
    number = next((b for k, a, b, c in tags if k == "NUMBER" and a == 0 and c > 0.86), 0)
    coverage = sum(n for n, _ in title)
    score = sum(n * c for n, c in title) / max(coverage, 1)
    return coverage >= 2 and score >= 0.91 and (coverage + number) / max(
        1, len(compact(row["text"]))
    ) >= 0.84, number


def heading(r, following, toc, mode):
    text = r["text"]
    key = compact(text)
    n = len(key)
    if r["cell"] or r["start"] or r["toc"] or PAGE.fullmatch(text):
        return None
    if (ANNEX.match(key) or ANNEX.match(text)) and n <= 64 and not re.search("。|；", key):
        return 1, "appendix", "annex"
    m = SECTION.match(key)
    if m and n <= 80 and not re.search("[。；]", key):
        return dict(编=2, 分编=3, 章=4, 节=5, 部分=3, 篇=2)[m[2]], "section", "section"
    if ARTICLE.match(key):
        return 12, "article", "article"
    if mode == "plain":
        return None
    if identity(text) in toc and n <= 88:
        return toc[identity(text)][0], "section", "toc"
    if r["outline"] and n <= 110 and not re.search("。|；", key):
        return 3 + r["outline"], "section", "outline"
    if n < 2 or n > 64 or re.search(r"[。；！？;!?]|[：:]$", key):
        return None
    evidence, number = hint(r) if mode == "bio" else (False, 0)
    strong = r["center"] or r["bold"]
    level = next((i for i, p in enumerate(LIST) if p.match(key)), None)
    if level is not None and (
        strong or n <= 16 and not re.search("[、，,].*[，,]", key) or evidence
    ):
        return 7 + level, "heading", "list" if strong or n <= 16 else "bio.list"
    if r["number"] and strong and following:
        return 7, "heading", "numbering"
    if evidence and following and not re.search("[，,=：:]", key) and n <= 42:
        if strong and r["line"] > 1 or number and number < n - 1:
            return 7 + min(3, key[:number].count(".")), "heading", "bio.title"
    return None


def _link_table_headers(cells):
    """Index header spans and row keys once, preserving the first five links in source order."""
    top = min(r["cell"][1] for r in cells)
    columns = defaultdict(list)
    positions = defaultdict(list)
    for r in cells:
        _, row, col, width, _ = r["cell"]
        bucket = positions[row, col]
        if len(bucket) == 5:
            # Multiple paragraphs can share a cell. Later ones cannot enter the first five.
            continue
        bucket.append(r["line"])
        if row == top:
            for x in range(col, col + width):
                columns[x].append(r["line"])

    for r in cells:
        _, row, col, _, origin = r["cell"]
        refs = set(columns[col]) if row > top else set()
        if col > 1:
            refs.update(positions[row, 1])
        if origin < row:
            refs.update(positions[origin, 1])
            refs.update(positions[origin, col])
        for coord in r.get("merged_left", ()):
            refs.update(positions[tuple(coord)])
        r["headers"] = sorted(refs)[:5]


def build(doc, mode="bio"):
    table = defaultdict(list)
    toc = {}
    nodes = []
    stack = []
    links = defaultdict(list)
    rows = doc["rows"]
    for r in rows:
        if not r["toc"]:
            continue
        s = r["text"]
        m = re.search(r"(\d{1,5})\s*$", s)
        if not m:
            continue
        title = identity(s[: m.start()])
        if len(title) < 2:
            continue
        depth = re.search(r"(\d+)$", r["style"])
        toc[title] = (3 + (int(depth[1]) if depth else 1), int(m[1]))
    for i, r in enumerate(rows):
        n = i + 1
        t = r["text"]
        key = compact(t)
        nextbody = i + 1 < len(rows) and (
            len(rows[i + 1]["text"]) >= 20 or bool(rows[i + 1]["cell"])
        )
        is_page = PAGE.fullmatch(t) is not None
        decision = heading(r, nextbody, toc, mode)
        if decision:
            rank, kind, via = decision
            if kind == "heading" and any(a[1] == "article" for a in stack) and rank > 7:
                decision = None
        if decision:
            rank, kind, via = decision
            while stack and stack[-1][0] >= rank:
                stack.pop()
            label = tag(ARTICLE.match(key)) if kind == "article" else (r["number"] + t)[:80]
        else:
            kind = "cell" if r["cell"] else "toc" if r["toc"] else "page" if is_page else "text"
            via = ""
            rank = 0
            label = ""
        parent = stack[-1][2] if stack else 0
        if decision:
            stack.append((rank, kind, n, label))
            if kind == "article":
                links[label].append(n)
        path = [j for _, _, j, _ in stack]
        path_labels = [name for _, _, _, name in stack]
        article = next((name for _, k, _, name in reversed(stack) if k == "article"), "")
        r.update(
            kind=kind,
            heading=bool(decision),
            reason=via,
            level=rank,
            parent=parent,
            path=path,
            label=label,
            article=article,
            path_labels=path_labels,
            refs=[],
            unresolved=[],
            headers=[],
            toc_page=toc.get(identity(t), (0, None))[1] if decision else None,
        )
        if r["cell"]:
            table[r["cell"][0]].append(r)
        if decision:
            nodes.append(dict(id=n, parent=parent, level=rank, label=label, kind=kind))
    for cells in table.values():
        _link_table_headers(cells)
    for r in rows:
        text = compact(r["text"])
        n = r["line"]
        for m in ART.finditer(text):
            address = tag(m)
            if address == r["article"] or "》" in text[max(0, m.start() - 12) : m.start()]:
                continue
            matches = links.get(address, [])
            if len(matches) == 1:
                r["refs"].append(matches[0])
            else:
                r["unresolved"].append(address)
        if "前款" in text and n > 1 and r["parent"] and rows[n - 2]["article"] == r["article"]:
            r["refs"].append(n - 1)
        r["refs"] = list(dict.fromkeys(r["refs"]))[:6]
        r["safe"] = r["kind"] not in ("toc", "page") and not risky(r["text"])
        r["context"] = []
        # Avoid reaching across an explicit parent. A lead sentence can govern a whole list.
        if r["kind"] == "text":
            for j in range(n - 1, max(0, n - 10), -1):
                prev = rows[j - 1]
                if prev["heading"] or prev["parent"] != r["parent"] or prev["cell"]:
                    break
                if prev["text"].endswith(("：", ":")) or (
                    j == n - 1 and not prev["text"].endswith(("。", "！", "？", "；"))
                ):
                    r["context"].append(j)
                    break
    return dict(**{k: v for k, v in doc.items() if k != "rows"}, rows=rows, nodes=nodes)
