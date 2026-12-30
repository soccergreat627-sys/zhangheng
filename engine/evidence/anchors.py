"""Question-local source addresses. No coordinate can be reused on another request."""

from engine.memory.records import terms
from engine.models.reader import mask_public
from zhangheng.search import risky


def hints(question, records, index):
    """Pointers to matching or competing conditions; never substitute these for the source."""
    keys = terms(question)
    output = []
    for pos, (doc, body, _) in enumerate(records[:5], 1):
        row = index.meta.get(doc["id"], {})
        if row.get("text") != doc["text"]:
            continue
        labels = []
        for typ, start, end in row.get("ner", ()):
            if typ not in ("SUBJECT", "CONDITION", "EXCEPTION") or not 2 <= end - start <= 18:
                continue
            fragment = doc["text"][start:end]
            if (
                fragment not in body
                or risky(fragment)
                or mask_public(fragment) != fragment
                or fragment in labels
            ):
                continue
            if fragment in question or (typ == "EXCEPTION" and terms(fragment) & keys):
                labels.append(fragment)
        if labels:
            output.append([pos, *labels[:2]])
    return output[:3]


def order_hints(q, c, needs):
    """Use independent user predicates, not the count of retrieved rows."""
    from engine.evidence.obligations import INTERROGATIVE

    for candidates in (needs, c.get("question_facets") or ()):
        if not 2 <= len(candidates) <= 8:
            continue
        offset = 0
        parts = []
        for part in candidates:
            start = q.find(part, offset)
            if start < 0 or not INTERROGATIVE.search(part) or len(part) > 58 or risky(part):
                break
            parts.append(part)
            offset = start + len(part)
        else:
            return parts
    return []


def bind_proposals(values, records):
    """Reconstruct one-to-many source addresses from real visible text only.

    Retain every competing occurrence for the subsequent joint optimizer.
    Reject the entire answer on one ungrounded item.
    """
    if not values or len(values) > 10:
        return []
    visible = [row for row in records if row[1] in row[0]["text"]]
    parts = []
    for value in values:
        if not isinstance(value, str) or not value.strip() or risky(value):
            return []
        rows = [row for row in visible if value in row[1] and value in mask_public(row[2])]
        if not rows:
            return []
        parts.append((value, rows))
    return parts


def compact_span(text, a, b, left, right):
    """Do not widen a multi-answer quotation into a new number or another clause."""
    from engine.evidence.assignment import QUANTITY
    from engine.evidence.spans import boundaries

    def independent(part):
        return bool(QUANTITY.search(part) or list(boundaries(part)))

    if independent(text[left:a]) or independent(text[b:right]):
        return a, b
    return left, right
