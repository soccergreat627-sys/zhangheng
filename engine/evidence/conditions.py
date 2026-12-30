"Conservative, source-relative checks for competing conditions in adjacent clauses.\n\nOnly vote on an explicit fact and a comparable predicate. A question about the\nthreshold is not itself a factual observation. Unknown comparisons stay neutral."

import re
import unicodedata

from engine.documents.articles import number

NUM = r"(?:\d+(?:\.\d+)?|[一二三四五六七八九十百千万两零]+)"

UNIT = r"(?:个?工作日|个?小时|个?钟头|分钟|个月|学年|年|日|天|人|名|家|项|分|公里|万元|元|%|次|岁)"

PRE = r"不超过|不低于|不少于|不满|不足|未满|低于|小于|超过|高于|多于|达到|满|大于|少于|至多|至少"

POST = r"及以上|及以下|以上|以下|以内|以外|之内|内"

QUANT = re.compile(
    "("
    + PRE
    + ")?("
    + NUM
    + ")("
    + UNIT
    + ")(?:[（(](?:含本数|含|含以上|含以下)[）)])?("
    + POST
    + ")?"
)

NEG = re.compile(r"(?:尚未|没有|并未|并不|未曾|未|没|不|无)([\u4e00-\u9fff]{2,6})")

BOUNDARY = re.compile(r"[；;。！？\n]")


def amount(n, u):
    value = float(n) if n[0].isdecimal() else number(n)
    u = u.lstrip("个")
    if u == "万元":
        value *= 10000
        u = "元"
    if u == "钟头":
        u = "小时"
    if u == "天":
        u = "日"
    return value, u


def current(question):
    q = unicodedata.normalize("NFKC", question).replace(" ", "")
    return re.split("改成|改为|换成|更正为|实际是|应该是|而是", q)[-1]


def facts(question):
    # Retain the newest correction. Units with several values can describe a comparison.
    q = current(question)
    seen = {}
    for m in QUANT.finditer(q):
        pre, n, u, post = m.groups()
        if pre or post or q[max(m.start() - 1, 0) : m.start()] in ("几", "多"):
            continue
        v, u = amount(n, u)
        seen[u] = v if u not in seen else None
    return {u: v for u, v in seen.items() if v is not None}


def relation(m, known):
    pre, n, u, post = m.groups()
    if not pre and not post:
        return 0
    v, u = amount(n, u)
    x = known.get(u)
    if x is None:
        return 0
    op = pre or post
    if op in ("以内", "内", "以下", "及以下", "之内", "至多", "不超过"):
        yes = x <= v
    elif op in ("以上", "及以上", "不少于", "满", "至少", "不低于", "达到"):
        yes = x >= v
    elif op in ("高于", "多于", "大于", "超过", "以外"):
        yes = x > v
    elif op in ("不足", "低于", "小于", "少于", "未满", "不满"):
        yes = x < v
    else:
        return 0
    # Do not assume an unmarked boundary includes/excludes equality across instruments.
    if x == v and ("不含" in m.string or "除外" in m.string):
        return 0
    return 1 if yes else -1


def polarity(q):
    if re.search("是否|是不是|有无|有没有|会不会|能不能", q):
        return []
    return [
        m[1][:2]
        for m in NEG.finditer(current(q))
        if not re.match(r"超过|少于|低于|高于|得|满|足|是|能|可以|需要", m[1])
    ]


def spans(text):
    start = 0
    for m in BOUNDARY.finditer(text):
        yield start, m.end(), text[start : m.end()]
        start = m.end()
    if start < len(text):
        yield start, len(text), text[start:]


def alternatives(query, text):
    """Return spans which compete in the same local context. No automatic substitution."""
    known = facts(query)
    neg = polarity(query)
    if not (known or neg):
        return ()
    pieces = list(spans(text))
    result = []
    for i, (a, b, clause) in enumerate(pieces):
        clause = unicodedata.normalize("NFKC", clause).replace(" ", "")
        # Restrict comparison to the governing part before a conclusion.
        head = re.split(r"[，,]|应当|可以|不得|必须|则", clause, 1)[0]
        hits = {j: relation(m, known) for j, m in enumerate(QUANT.finditer(head))}
        numeric = [n for n in hits.values() if n]
        vote = min(numeric, default=0)
        for term in neg:
            pat = "(?:未|没|不|无|没有|未曾)(?:[\\u4e00-\\u9fff]?(?:和|及|或))?" + re.escape(term)
            if re.search(pat, head):
                vote = 1
            elif term in head and re.search(pat, text):
                vote = -1
        result.append((a, b, vote))
    if not any(v > 0 for a, b, v in result) or not any(v < 0 for a, b, v in result):
        return ()
    return tuple(result)


def contradicts(q, doc, a, b):
    return any(v < 0 and a < end and b > start for start, end, v in alternatives(q, doc["text"]))


def neighbor_conflict(query, hit, rows):
    """Compare paired adjacent paragraphs only for the same explicit threshold or verb.
    A different heading or skipped source row breaks the relation.
    """
    doc, a, b = hit
    if not (facts(query) or polarity(query)):
        return False
    key = doc["text"]

    def shared(x, y):
        def thresholds(t):
            head = re.split("[，,；;。]", unicodedata.normalize("NFKC", t).replace(" ", ""))[0]
            return {amount(m[2], m[3]) for m in QUANT.finditer(head) if m[1] or m[4]}

        return bool(
            thresholds(x) & thresholds(y) or any(t in x and t in y for t in polarity(query))
        )

    for other, _, _ in rows:
        if (
            other["source"] != doc["source"]
            or other["title"] != doc["title"]
            or abs(other["id"] - doc["id"]) != 1
            or not shared(key, other["text"])
        ):
            continue
        text = key + "\n" + other["text"]
        if any(v < 0 and a < j and b > i for i, j, v in alternatives(query, text)):
            return True
    return False


def distinguish(q, chunk):
    # Competing branches are explicitly separated for reading. Keep original bytes for binding.
    votes = alternatives(q, chunk)
    if not votes:
        return chunk
    return "".join(
        ("〔相符〕" if vote == 1 else "〔条件不符〕" if vote == -1 else "") + chunk[a:b]
        for a, b, vote in votes
    )
