"Workbench search and notebook writes, compatible with existing public snapshots."

import re
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta
from unicodedata import normalize

from library64 import Library, _terms
from notebook64 import Notebook, _fold, _stamp, _text, _topic

_NUM = r"[0-9一二三四五六七八九十百千万零〇两]{1,14}"

_ADDRESS = re.compile(r"第?(" + _NUM + r")条(?:之(" + _NUM + r"))?")

_SPACED = re.compile(r"第\s*(" + _NUM + r")\s*条(?:\s*之\s*(" + _NUM + r"))?")

_DIGITS = str.maketrans("零〇一二两三四五六七八九", "001223456789")


def _value(chars):
    """Normalize Chinese, positional and Arabic numerals without substring matches."""
    whole = group = number = 0
    for char in chars.translate(_DIGITS):
        if char.isdecimal():
            number = 10 * number + int(char)
        elif char == "万":
            whole += (group + number or 1) * 10000
            group = number = 0
        else:
            group += (number or 1) * {"十": 10, "百": 100, "千": 1000}[char]
            number = 0
    return whole + group + number


def _address(match):
    if match:
        return _value(match[1]), _value(match[2]) if match[2] else None


def _entry_address(entry):
    # A leading article label beats a coarse legacy tag. Mentions in the body
    # of a different article are not the requested provision.
    if entry.kind == "article":
        # Preserve the gap before a numbered list, e.g. “第十九条之一 一、…”.
        raw = normalize("NFKC", entry.source["text"]).strip().lstrip("【[").lstrip()
        heading = _address(_SPACED.match(raw))
        if heading:
            return heading
    for label in (entry.article, entry.source.get("locator")):
        if label:
            text = "".join(normalize("NFKC", label).split()).strip("【】[]")
            address = _address(_ADDRESS.fullmatch(text))
            if address:
                return address
    if entry.kind == "text":
        body = entry.body.lstrip("【[")
        if body.startswith("第"):
            return _address(_ADDRESS.match(body))


_CHAPTER_LABEL = re.compile(r"^第\s*" + _NUM + r"\s*(?:编|章|节|部分)")


def article_gaps(articles):
    """Only flag gaps between actual adjacent labels in a monotone outline.
    A jump says nothing about why the headings are absent in this snapshot.
    """
    ns = []
    for x in articles:
        m = _address(_SPACED.match(normalize("NFKC", x["title"]).lstrip()))
        if m and m[1] is None:
            ns.append(m[0])
    if len(ns) < 3 or any(b <= a for a, b in zip(ns, ns[1:])):
        return []
    return [[a, b] for a, b in zip(ns, ns[1:]) if b > a + 1][:5]


class Library682(Library):
    def _build_view(self, key):
        entries, headings = super()._build_view(key)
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
        return super().read(key, query, center, offset, limit)

    @staticmethod
    def _hits(entries, terms):
        addresses = {_address(_ADDRESS.fullmatch(term)) for term in terms}
        addresses.discard(None)
        if not addresses:
            return Library._hits(entries, terms)
        other = [term for term in terms if not _ADDRESS.fullmatch(term)]
        candidates = Library._hits(entries, other)
        return [i for i in candidates if _entry_address(entries[i]) in addresses]


class Notebook682(Notebook):
    """Revision-scoped optimistic concurrency checks, no database migration."""

    def summary(self):
        with self._transaction() as db:
            rows = [
                dict(row)
                for row in db.execute(
                    "SELECT id, row_id, topic FROM evidence_notes64 WHERE revision=? "
                    "ORDER BY updated_at DESC, id DESC",
                    (self.revision,),
                )
            ]
        topics = sorted({row["topic"] for row in rows if row["topic"]}, key=_fold)
        return dict(total=len(rows), topics=topics, rows=rows)

    def _current(self, db, note_id, expected):
        if not isinstance(expected, str) or not expected:
            raise ValueError("缺少笔记版本，请刷新后重试。")
        current = self._fetch(db, note_id)
        if current["updated_at"] != expected:
            raise ValueError("这条笔记已在其他窗口修改，请先保留草稿，刷新后核对。")
        return current

    def update(self, id, note, topic, expected=None):
        note, topic = _text(note, "注释", 4000), _topic(topic)
        with self._transaction(write=True) as db:
            current = self._current(db, id, expected)
            if current["stale"]:
                raise ValueError("原文已变化，请核对后重新收藏")
            # Even where the system clock is coarse or has moved backwards,
            # every successful edit must invalidate the previous timestamp.
            stamp = _stamp()
            if stamp <= expected:
                stamp = (datetime.fromisoformat(expected) + timedelta(microseconds=1)).isoformat(
                    timespec="microseconds"
                )
            db.execute(
                "UPDATE evidence_notes64 SET note=?, topic=?, updated_at=? WHERE revision=? AND id=?",
                (note, topic, stamp, self.revision, id),
            )
            return self._fetch(db, id)

    def remove(self, id, expected=None):
        with self._transaction(write=True) as db:
            self._current(db, id, expected)
            db.execute(
                "DELETE FROM evidence_notes64 WHERE revision=? AND id=?", (self.revision, id)
            )
