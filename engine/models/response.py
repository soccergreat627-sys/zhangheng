"Opt-in latency budget. Same verified graph and evidence. One inference at most."

from difflib import SequenceMatcher
from functools import lru_cache

from engine.retrieval.hybrid import split
from zhangheng.search import canonical, compact, grams, risky


def align_fields(values, question):
    """Only accept a flat field map with a unique one-to-one assignment to actual subquestions."""
    labels = list(values)
    if not 1 <= len(labels) <= 8 or any(
        type(k) != str or risky(k) or not compact(k) or len(k) > 160 for k in labels
    ):
        return None
    if any(type(v) not in (str, int, float) and v is not None for v in values.values()):
        return None
    topics = split(question)
    if len(topics) != len(labels):
        return None

    def strength(a, b):
        x = canonical(a)
        y = canonical(b)
        if not x or not y:
            return 0.0
        tokens = set(grams(x))
        other = set(grams(y))
        common = len(tokens & other)
        span = SequenceMatcher(None, x, y, autojunk=False).find_longest_match().size
        if common == 0 and span < 2:
            return 0.0
        return common / max(len(tokens), 1) + span / max(len(x), 1) + 0.25 * common

    scores = [[strength(a, b) for a in labels] for b in topics]

    @lru_cache(None)
    def best(i, used):
        if i == len(labels):
            return [(0.0, ())]
        options = []
        for j, score in enumerate(scores[i]):
            if used >> j & 1 or score < 0.38:
                continue
            for tail, path in best(i + 1, used | 1 << j):
                options.append((score + tail, (j,) + path))
        return sorted(options, reverse=True)[:2]

    result = best(0, 0)
    if not result or len(result) > 1 and result[0][0] - result[1][0] < 0.15:
        return None
    return [values[labels[j]] for j in result[0][1]]


def unwrap(rec, question):
    if not isinstance(rec, dict):
        return None
    if set(rec) == {"answer"}:
        value = rec["answer"]
        if isinstance(value, list):
            return value
        if not isinstance(value, dict):
            return None
        if set(value) == {"a"}:
            return value["a"] if isinstance(value["a"], list) else None
        return align_fields(value, question)
    if set(rec) == {"a"}:
        v = rec["a"]
        return [] if v is None else v
    if rec and set(rec) == set(map(str, range(1, len(rec) + 1))):
        return [rec[str(n)] for n in range(1, len(rec) + 1)]
    return None
