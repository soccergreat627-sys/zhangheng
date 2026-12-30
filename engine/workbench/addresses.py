"""Chinese and Arabic article numbers for search, gaps and nested clauses."""

import re
from unicodedata import normalize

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
