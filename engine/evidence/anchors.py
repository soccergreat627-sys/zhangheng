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


def addresses(values, records):
    """Only user-visible literal text counts. Disallow fallback to another candidate row."""
    if not values or len(values) > 10:
        return []
    parts = []
    for item in values:
        if not isinstance(item, list) or len(item) != 2:
            return []
        number, value = item
        if type(number) != int or not 1 <= number <= len(records) or not isinstance(value, str):
            return []
        record = records[number - 1]
        if (
            not value.strip()
            or risky(value)
            or value not in record[1]
            or value not in mask_public(record[2])
        ):
            return []
        parts.append((value, [record]))
    return parts
