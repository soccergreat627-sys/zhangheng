"""Read, validate and repair evidence across document boundaries."""

import unicodedata
from time import perf_counter

from engine.evidence import obligations, resolution
from engine.evidence.assignment import resolve
from engine.evidence.literal import literal
from engine.models.settings import require
from engine.retrieval.expansion import bundle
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


def read_spans(s, rt, wide=False):
    task = rt.context.task
    groups, records, needs = bundle(s, rt, wide)
    if not records:
        return dict(bound={}, pending=[], flags={0: "missing"})
    if wide:
        groups["逐项核对"] = needs
    start = perf_counter()
    task.calls += 1
    values, used = task.model.transact("ground", s["effective"], groups)
    used = task.record_usage(used)
    task.log("条件复核" if wide else "逐项取证", f"{len(records)} 段 · {used} token", start)
    if not values:
        return dict(flags={0: "missing" if values == [] else "invalid"}, bound={}, pending=[])
    values = [recover(value, records) for value in values]
    return dict(
        flags={},
        bound={},
        pending=[],
        pools={0: [r[0] for r in records]},
        payload=(values, needs, records),
    )


def attribute(s, rt):
    if not s["context"].get("flexible"):
        return obligations.attribute(s, rt)
    return read_spans(s, rt)


def validate(s, rt):
    result = resolve(s, rt) if s["context"].get("flexible") else resolution.validate(s, rt)
    if not s["context"].get("flexible"):
        return result
    if not result.get("bound") and not s.get("payload") and s.get("flags", {}).get(0) == "missing":
        result["pending"] = []
    return result


def reconcile(s, rt):
    # Reuse the original ranked pool and bind again, never widening the file scope.
    idx = rt.context.task.index
    task = rt.context.task
    ids = task.ranking[-1]
    wide = dict(s, pools={0: [idx.lookup[i] for i in ids]})
    require(task.calls == 1, "复核次数不符")
    patch = read_spans(wide, rt, True)
    if patch.get("payload"):
        patch.update(resolve(dict(wide, **patch), rt, False))
    patch["pending"] = []
    return patch
