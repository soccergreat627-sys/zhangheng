"Browse one mounted, filtered snapshot. No disk access, external calls or model state.\n\nReaders use the index's row ids, not line numbers. Offsets are zero-based counts of\nvisible results. A center id switches a search to unfiltered, in-document context.\nComparison is an exploratory lexical alignment, never an assertion of legal change."

from __future__ import annotations

import re
from bisect import bisect_left
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from functools import lru_cache
from unicodedata import normalize

from engine.workbench.addresses import _ADDRESS, _CHAPTER_LABEL, _SPACED, _address, _entry_address

_NUM = r"[0-9０-９一二三四五六七八九十百千万零〇两]{1,14}"

_ART = re.compile(r"^\s*[【\[]?第\s*" + _NUM + r"\s*条(?:之" + _NUM + r")?[】\]]?")

_CHAPTER = re.compile(r"^\s*第\s*" + _NUM + r"\s*(编|章|节|篇|部分)")

_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]")

_MAX_CANDIDATES = 800


def _fold(s):
    return "".join(normalize("NFKC", s).casefold().split())


def _terms(query):
    if not isinstance(query, str) or len(query) > 160 or _ILLEGAL.search(query):
        raise ValueError("检索词须为不超过 160 字的文本")
    return tuple(dict.fromkeys(normalize("NFKC", query).casefold().split()))


def _integer(n, name, minimum=0, maximum=2**63 - 1):
    if type(n) is not int or not minimum <= n <= maximum:
        raise ValueError(f"{name}须为 {minimum} 到 {maximum} 之间的整数")
    return n


def _page(offset, limit):
    _integer(offset, "偏移量")
    _integer(limit, "每页条数", 1, 100)


@dataclass(frozen=True, slots=True)
class _Entry:
    source: dict
    path: str
    article: str
    kind: str
    headers: str
    body: str
    searchable: str


class DocumentLibrary:
    """The only data source is idx.docs and metadata for those active rows."""

    def __init__(self, idx):
        self._rows = idx.docs
        self._meta = getattr(idx, "meta", {})
        self._outline = getattr(getattr(idx, "outline", None), "by_id", {})
        self._tables = getattr(getattr(idx, "context_index", None), "info", {})
        self._positions = {}
        self._docs = {}
        self._starts = {}
        records = {d["project"]: d for d in getattr(idx, "catalog", ())}
        for pos, row in enumerate(self._rows):
            key, uid = row["project"], row["id"]
            if type(uid) is not int or uid < 0 or uid in self._positions:
                raise ValueError("片段编号无效或重复")
            if key not in self._docs:
                d = records.get(key, {})
                title = d.get("title") or getattr(idx, "names", {}).get(key) or key
                self._starts[key] = pos
                self._docs[key] = dict(
                    key=key,
                    title=title,
                    count=0,
                    group=d.get("group") or "",
                    code=str(d.get("id") or ""),
                )
            first = self._rows[self._starts[key]]
            doc = self._docs[key]
            if (
                pos != self._starts[key] + doc["count"]
                or row.get("source") != first.get("source")
                or row.get("version") != first.get("version")
            ):
                raise ValueError("文档范围不连续或包含多个来源版本")
            doc["count"] += 1
            self._positions[uid] = pos
        self._names = {
            k: tuple(_fold(d[s]) for s in ("title", "key", "code", "group"))
            for k, d in self._docs.items()
        }
        # Instance-local bounded cache. Cache only source views, never user queries.
        self._view = lru_cache(maxsize=6)(self._build_view)

    def _doc(self, key):
        if not isinstance(key, str) or key not in self._docs:
            raise ValueError("请选择当前资料库中的文件")
        return self._docs[key].copy()

    def _locate(self, uid):
        pos = self._positions.get(_integer(uid, "片段编号"))
        if pos is None:
            raise ValueError("当前资料库中没有该片段")
        key = self._rows[pos]["project"]
        return key, pos - self._starts[key]

    def catalog(self, query="", offset=0, limit=30):
        """Search names, catalog ids and categories. Never expose local paths."""
        _page(offset, limit)
        terms = _terms(query)
        found = []
        for key, fields in self._names.items():
            if not all(any(t in v for v in fields) for t in terms):
                continue
            phrase = "".join(terms)
            rank = (
                0
                if not terms or phrase in fields[:3]
                else 1
                if any(v.startswith(phrase) for v in fields[:2])
                else 2
                if all(t in fields[0] or t in fields[1] for t in terms)
                else 3
            )
            found.append((rank, key))
        found.sort(key=lambda x: x[0])
        return dict(
            total=len(found),
            offset=offset,
            limit=limit,
            docs=[self._doc(k) for _, k in found[offset : offset + limit]],
        )

    def _links(self, row, ids, labels):
        # Quarantined or foreign ancestors may still have labels in the parser's
        # raw path. Resolve only against visible rows in this exact source.
        for uid in ids:
            pos = self._positions.get(uid)
            if pos is None or uid == row["id"]:
                continue
            other = self._rows[pos]
            if other["project"] != row["project"]:
                continue
            if labels:
                value = self._meta.get(uid, {}).get("label")
            else:
                value = other["text"][:64]
            if value:
                yield value

    def _structure(self, row):
        uid, text = row["id"], row["text"]
        m = self._meta.get(uid)
        if not m:
            parent, article = self._outline.get(uid, ("", ""))
            chapter, start = _CHAPTER.match(text), _ART.match(text)
            kind, depth = "text", 0
            if chapter and len(text) <= 96:
                kind, depth = "section", {"章": 2, "节": 3}.get(chapter[1], 1)
            elif start:
                kind, depth = "article", 1 + parent.count(" / ") + bool(parent)
                article = article or start[0].strip()
            path = " / ".join(filter(None, (parent, article)))
            return path, article, kind, "", depth, text
        kind, links = m.get("kind", "text"), m.get("links", {})
        label = m.get("label", "")
        if "path" in links:
            levels = list(self._links(row, links["path"], True))
            if label:
                levels.append(label)
        else:
            levels = list(m.get("path_labels", ()))
        depth = max(1, len(levels)) if kind in ("section", "appendix", "heading", "article") else 0
        article = m.get("article", "")
        headers = ""
        if m.get("cell"):
            table, r, c = m["cell"][:3]
            ids = list(links.get("table", ()))
            if uid in self._tables:
                _, _, top, left = self._tables[uid]
                ids.extend((*top, *left))
            values = list(dict.fromkeys(self._links(row, ids, False)))[:8]
            headers = " / ".join(values)
            levels.append(f"表{table} 第{r}行第{c}列")
            levels.extend(values)
        title = text if kind == "article" else label or text
        return " / ".join(levels), article, kind, headers, depth, title

    def _entries(self, key):
        start = self._starts[key]
        entries, headings = [], []
        for pos in range(start, start + self._docs[key]["count"]):
            row = self._rows[pos]
            path, article, kind, headers, depth, title = self._structure(row)
            if depth:
                headings.append((row["id"], title if len(title) <= 64 else title[:63] + "…", depth))
            body = _fold(row["text"])
            searchable = body + "\0" + _fold(headers) if headers else body
            entries.append(_Entry(row, path, article, kind, headers, body, searchable))
        return tuple(entries), tuple(headings)

    def _item(self, key, position, hit=False, view=None):
        # A notebook can reference many files. Resolve a single saved source
        # without building or evicting entire document views for each note.
        if view is None:
            row = self._rows[self._starts[key] + position]
            path, article, kind = self._structure(row)[:3]
        else:
            e = view[position]
            row, path, article, kind = e.source, e.path, e.article, e.kind
        m = self._meta.get(row["id"], {})
        return dict(
            id=row["id"],
            text=row["text"],
            locator=row.get("locator", ""),
            path=path,
            article=article,
            kind=kind,
            paragraph=m.get("p"),
            line=m.get("line"),
            span=[m["start"], m["end"]] if "start" in m and "end" in m else None,
            cell=list(m["cell"]) if m.get("cell") else None,
            position=position + 1,
            hit=hit,
            doc=self._doc(key),
        )

    def row(self, id):
        return self._item(*self._locate(id))

    @staticmethod
    def _term_hits(entries, terms):
        if not terms:
            return range(len(entries))
        # Only complete identifiers can match metadata. A numeric amount should
        # not bring back every line or article number containing those digits.
        return [
            p
            for p, e in enumerate(entries)
            if all(
                t in e.searchable or t == e.article or t == e.source.get("locator") for t in terms
            )
        ]

    def _page_rows(self, key, query="", center=None, offset=0, limit=24):
        _page(offset, limit)
        terms, doc = _terms(query), self._doc(key)
        if center is not None:
            project, focus = self._locate(center)
            if project != key:
                raise ValueError("指定片段不属于所选文件")
        entries, outline = self._view(key)
        hits = self._hits(entries, terms)
        selected = hits
        if center is not None:
            selected = range(len(entries))
            offset = max(0, min(focus - limit // 2, len(entries) - limit))
        positions = selected[offset : offset + limit]
        rows = [
            self._item(key, p, bool(terms) and (center is None or p in hits), entries)
            for p in positions
        ]
        return dict(
            doc=doc,
            total=len(selected),
            offset=offset,
            limit=limit,
            center=center,
            hits=len(hits),
            rows=rows,
            outline=[dict(id=i, title=t, level=v) for i, t, v in outline],
        )

    def _build_view(self, key):
        entries, headings = self._entries(key)
        if headings:
            return entries, headings

        # Some Word templates wrap the entire body in one layout cell. Do not
        # treat isolated article numbers in a real data grid as headings.
        def addr(e):
            return tuple((self._meta.get(e.source["id"], {}).get("cell") or ())[:3])

        sizes = Counter(addr(e) for e in entries)
        found = []
        expanded = list(entries)
        for i, e in enumerate(entries):
            cell = addr(e)
            if not cell or sizes[cell] < 3:
                continue
            label = e.source["text"].strip()
            line = normalize("NFKC", label)
            a = _SPACED.match(line)
            if a:
                expanded[i] = replace(e, article=a[0])
                depth = 2
            elif _CHAPTER_LABEL.match(line) and len(line) <= 80:
                depth = 1
            else:
                continue
            found.append((e.source["id"], label[:63] + ("…" if len(label) > 63 else ""), depth))
        return (tuple(expanded), tuple(found)) if len(found) >= 2 else (entries, headings)

    def read(self, key, query="", center=None, offset=0, limit=24):
        if query:
            _terms(query)  # Validate the original length and characters before folding.
            query = _SPACED.sub(lambda m: "".join(m[0].split()), normalize("NFKC", query))
        return self._page_rows(key, query, center, offset, limit)

    @staticmethod
    def _hits(entries, terms):
        addresses = {_address(_ADDRESS.fullmatch(term)) for term in terms}
        addresses.discard(None)
        if not addresses:
            return DocumentLibrary._term_hits(entries, terms)
        other = [term for term in terms if not _ADDRESS.fullmatch(term)]
        candidates = DocumentLibrary._term_hits(entries, other)
        return [i for i in candidates if _entry_address(entries[i]) in addresses]


def _sample(indices):
    if len(indices) <= _MAX_CANDIDATES:
        return indices
    # Cover both ends and the interior of long files. A narrower query can reach
    # any row, including ones omitted from the unfiltered preview.
    return [
        indices[i * (len(indices) - 1) // (_MAX_CANDIDATES - 1)] for i in range(_MAX_CANDIDATES)
    ]


def _diff(left, right):
    """Unicode code point ranges [start,end) in each original row."""
    ls, rs = [], []
    # Long repeated boilerplate can otherwise make even a one-digit edit costly.
    start, a, b = 0, len(left), len(right)
    while start < min(a, b) and left[start] == right[start]:
        start += 1
    while start < min(a, b) and left[a - 1] == right[b - 1]:
        a -= 1
        b -= 1
    equal = start + len(left) - a
    matcher = SequenceMatcher(None, left[start:a], right[start:b], autojunk=False)
    for op, i, end_i, j, end_j in matcher.get_opcodes():
        if op == "equal":
            equal += end_i - i
            continue
        if i != end_i:
            ls.append([start + i, start + end_i])
        if j != end_j:
            rs.append([start + j, start + end_j])
    return ls, rs, 2.0 * equal / (len(left) + len(right))


_VALUES = re.compile(
    r"\d+(?:[.,]\d+)*|[零一二三四五六七八九十百千万亿两]+(?=[元份项人年月天日周时分秒倍万亿])"
)

_PUNCT = re.compile(r"[^\w#]+")

_PREFIX = re.compile(r"^(?:[（(]" + _NUM + r"[）)]|" + _NUM + r"[、.](?![0-9]))")


def _content(entry):
    return _PREFIX.sub("", _ART.sub("", entry.body)).strip(",。;")


def _tokens(entry):
    text = _content(entry)
    text = _PUNCT.sub("", _VALUES.sub("#", text))
    # A cell's row and column labels disambiguate short values in unrelated tables.
    if entry.headers:
        text = _fold(entry.headers) + "\0" + text
    return {text[p : p + 2] for p in range(len(text) - 1)} or {text}


def _align(xs, ys, a, b):
    """Use rare shared bigrams for candidates. No all-pairs string diffs."""
    used_x, used_y, selected = set(), set(), []

    # Reserve identical lines in source order, even when they outnumber the
    # bounded shortlist. Never match a free-standing value to a table cell.
    def identity(e):
        return e.source["text"], e.kind == "cell", e.headers

    exact = defaultdict(deque)
    for j in b:
        exact[identity(ys[j])].append(j)
    for i in a:
        matches = exact.get(identity(xs[i]))
        if matches:
            j = matches.popleft()
            used_x.add(i)
            used_y.add(j)
            selected.append((2, 1.0, i, j, 1.0))
    postings = defaultdict(list)
    targets = {}
    for j in b:
        if j in used_y:
            continue
        y = ys[j]
        targets[j] = _tokens(y)
        for term in targets[j]:
            postings[term].append(j)
    edges = []
    for i in a:
        if i in used_x:
            continue
        x = xs[i]
        tokens = _tokens(x)
        seeds = sorted((k for k in tokens if k in postings), key=lambda k: (len(postings[k]), k))
        shortlist = Counter()
        near = i * len(ys) // len(xs)
        for term in seeds[:24]:
            positions = postings[term]
            # Bound work even for hundreds of duplicated cells or boilerplate.
            start = max(0, min(bisect_left(positions, near) - 24, len(positions) - 48))
            shortlist.update(positions[start : start + 48])
        for j in sorted(shortlist, key=lambda k: (-shortlist[k], abs(k - near), k))[:20]:
            y = ys[j]
            if (x.kind == "cell") != (y.kind == "cell"):
                continue
            other = targets[j]
            shared = len(tokens & other)
            total = len(tokens) + len(other)
            score = 2.0 * shared / total
            same = x.source["text"] == y.source["text"]
            if not same and (shared < 2 or score < 0.30):
                continue
            if x.kind == "cell" and (x.headers or y.headers) and score < 0.65:
                continue
            # Prefer substantial matches over very short headings. Keep exact
            # matches ahead of approximate choices during one-to-one assignment.
            quality = score * min(1.0, 0.60 + shared / 40.0)
            edges.append((same, quality, score, i, j, abs(j - near)))
    edges.sort(key=lambda t: (not t[0], -t[1], t[5], t[3], t[4]))
    for same, quality, score, i, j, _ in edges:
        if i in used_x or j in used_y:
            continue
        used_x.add(i)
        used_y.add(j)
        # Rank substantive wording/amount differences above renumbering and
        # typography. The display score is calculated from the raw strings.
        priority = 2 if same else int(_content(xs[i]) == _content(ys[j]))
        selected.append((priority, quality, i, j, 1.0 if same else score))
    selected.sort(key=lambda t: (t[0], -t[1], t[2], t[3]))
    out = [(i, j, score) for _, _, i, j, score in selected]
    # Alternate residual rows so a document with many unique lines cannot hide
    # every unmatched row of its counterpart. They are not paired by position.
    la = [i for i in a if i not in used_x]
    rb = [j for j in b if j not in used_y]
    for p in range(max(len(la), len(rb))):
        if p < len(la):
            out.append((la[p], None, 0.0))
        if p < len(rb):
            out.append((None, rb[p], 0.0))
    return out
