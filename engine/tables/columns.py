"Keep the document, table, row and column intent as independent evidence."

import re

from engine.evidence.minimum import minimum
from engine.routing.selection import pairs
from engine.tables.rows import DATE, Tables, order_columns, positive, roles, uniq

TEXT = re.compile("正文|文字|说明|段[落中内里]|[这同那]段|叙述|概况|回顾|原文|表[前后]|[条款]规定")

CELL = re.compile(
    r"表[内中格上里头一二三四五六七八九十\d]|[原附张查看]表|行[内的名里]|[这同几三两一上下]行|列|栏|基期|基数|属性"
)

PRESERVE = re.compile(
    r"照[着前旧]|相同|不变|不动|保留|沿用|不改|同[样一两三四五\d]|这[几两三四五\d]|仍[是按取然]|还是|依旧|原[序列样顺]|刚才|照抄|照填"
)

RESTRICT = re.compile(
    "仅|只|单[取独看]|改[为看成问]|换[成到]|不[取看用要]|别[看用取]|最后|其中|那一"
)


def axis_count(q):
    a = re.search("([两二三四五六2-6])[列格项栏个数条]", q)
    if not a:
        return 0
    return dict(zip("两二三四五六", [2, 2, 3, 4, 5, 6])).get(
        a[1], int(a[1]) if a[1].isdigit() else 0
    )


def clause_priority(text, q):
    # Repeated occurrences of a single number or subject get no extra vote.
    words = pairs(q)
    hit = words & pairs(text)
    anchors = set(re.findall(r"(?:19|20)\d\d", q))
    return len(hit) + 2 * sum(y in text for y in anchors)


def prefer_text(query, pool, idx):
    if TEXT.search(query) and not re.search("看表|查表|换表|表内|从表|改.{0,3}表|附表", query):
        return True
    if CELL.search(query):
        return False
    if not pool:
        return False
    prose = [x for x in pool[:5] if not (idx.meta.get(x["id"]) or {}).get("cell")]
    if not prose:
        return False
    return any(
        len(re.findall(r"\d+(?:\.\d+)?", x["text"])) >= 2 and clause_priority(x["text"], query) >= 5
        for x in prose
    )


def prioritize(seq, q, index):
    # A single paragraph may satisfy multiple predicates. Preserve it at the front
    # if it independently covers more query terms than the competing seed.
    if not seq:
        return seq
    prefix = seq[:8]
    score = lambda x: clause_priority(x["text"], q)
    best = max(prefix, key=score)
    if score(best) >= max(5, score(seq[0]) + 3) and not (index.meta.get(best["id"]) or {}).get(
        "cell"
    ):
        return [best] + [x for x in seq if x["id"] != best["id"]]
    return seq


def field_plan(g, question):
    old = g.get("oldcols") or []
    q = positive(question)
    n = axis_count(q)
    keys = roles(q) - {"unit"}
    years = DATE.findall(q)
    keep = bool(old and not years and not keys and (PRESERVE.search(question) or n == len(old)))
    if keep and (not n or n == len(old)):
        return list(old)
    # Repeated row headings and ambiguous multi-column headings stay model decisions.
    rows = uniq(entry[1] for entry in g["codes"].values())
    if not rows:
        return []
    top = rows[0]
    if not keys and not years:
        return []
    if len(keys) == 1 and not years and (RESTRICT.search(question) or len(q) < 22):
        kinds = next(iter(keys))
        cols = [c for c, h, i in top.cells if kinds in roles(h)]
        if len(cols) == 1 and n <= 1:
            return cols
        if kinds in ("base", "target") and n <= 1:
            dated = [(int(y), c) for c, h, i in top.cells for y in DATE.findall(h)]
            if len(dated) == 2 and len(set(y for y, c in dated)) == 2:
                return [(min if kinds == "base" else max)(dated)[1]]
    cols = order_columns(top, q, [])
    if len(cols) == 1 and years and not n and not keys and RESTRICT.search(question):
        return cols
    if n >= 2 and n == len(cols) and len(years) > 0:
        return cols
    return []


class Grid(Tables):
    def select(self, p, query, ranked, history=None):
        if prefer_text(query, ranked, self.idx):
            return
        g = super().select(p, query, ranked, history)
        if not g:
            return
        selected = field_plan(g, query)
        g["column_plan"] = selected
        if selected:
            ordered = sorted(
                [item for item in g["codes"].values() if item[2] in selected],
                key=lambda item: selected.index(item[2]),
            )
            if ordered:
                g["priority"] = [ordered[0][0]] + g["priority"]
        return g


def constrain(g, chosen, q):
    if not chosen:
        return []
    fields = g.get("column_plan") or []
    if not fields or len({r for d, r, c, h in chosen}) != 1:
        return chosen
    row = chosen[0][1]
    if row.key != next(iter(g["codes"].values()))[1].key:
        return chosen
    by = {c: e for e in g["codes"].values() for d, r, c, h in [e] if r == row}
    if (
        len(fields) != len(set(fields))
        or not all(c in by for c in fields)
        or len(fields) < minimum(q)
    ):
        return chosen
    if len(chosen) > len(fields) and not (RESTRICT.search(q) or axis_count(q) == len(fields)):
        return chosen
    return [by[c] for c in fields]


def question_parts(q):
    # Provide an order hint only when the question has independently answerable clauses.
    clauses = [k.strip() for k in re.split("[，。；,;！？?]", q) if k.strip()]
    out = [
        s
        for s in clauses
        if re.search(
            "多少|几[个项名所年月万人家亩]|哪[个些项年]|何时|多[长大久]|[谁啥]|什么|多久", s
        )
    ]
    if not 2 <= len(out) <= 6:
        return []
    return [s[-18:] for s in out]
