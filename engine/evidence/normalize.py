"""Recover a continuous source span after Unicode normalization."""

import unicodedata

from engine.evidence.literal import literal
from zhangheng.search import risky


def recover(value, rows):
    if not isinstance(value, str) or not value or risky(value):
        return value
    val = literal(value, rows)
    if any(val in t for d, t, h in rows):
        return val

    # Only align 1:1 characters or whitespace. Preserve original punctuation, negation and units.
    def norm(text):
        return "".join(unicodedata.normalize("NFKC", c) for c in text if not c.isspace())

    key = norm(val)
    if len(key) < 2:
        return val
    options = set()
    for _, t, _ in rows:
        if key not in norm(t):
            continue
        offsets = [
            i for i, c in enumerate(t) if not c.isspace() for _ in unicodedata.normalize("NFKC", c)
        ]
        start = norm(t).find(key)
        actual = t[offsets[start] : offsets[start + len(key) - 1] + 1]
        if norm(actual) == key:
            options.add(actual)
    return options.pop() if len(options) == 1 else val
