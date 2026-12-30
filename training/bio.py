"""BIO labels over original Unicode code points, with half-open [start, end) spans."""

import math
from itertools import pairwise

TYPES = {
    "structure": ("NUMBER", "TITLE", "PAGE"),
    "condition": ("SUBJECT", "MONEY", "TIME", "CONDITION", "EXCEPTION"),
}


def labels_for(task):
    return ["O", *(f"{prefix}-{kind}" for kind in TYPES[task] for prefix in ("B", "I"))]


def check_spans(text, spans, task):
    """Reject malformed or overlapping labels before starting the optimizer."""
    if not isinstance(spans, list):
        raise TypeError("spans must be a list of [start, end, type]")
    result = []
    for row in spans:
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            raise ValueError("invalid span")
        start, end, kind = row
        if (
            type(start) is not int
            or type(end) is not int
            or not 0 <= start < end <= len(text)
            or kind not in TYPES[task]
        ):
            raise ValueError("unknown label or out-of-range span")
        if text[start].isspace() or text[end - 1].isspace():
            raise ValueError("span includes leading/trailing whitespace")
        result.append((start, end, kind))
    result.sort()
    if any(x[1] > y[0] for x, y in pairwise(result)):
        raise ValueError("a BIO head cannot represent overlapping spans")
    return result


def encode(text, offsets, spans, task):
    """Map annotations to actual tokenizer offsets, ignoring padding and boundary tokens."""
    labels = labels_for(task)
    tags = [-100 if a == b else 0 for a, b in offsets]
    for start, end, kind in check_spans(text, spans, task):
        ids = [i for i, (a, b) in enumerate(offsets) if a < b and a < end and start < b]
        if not ids or offsets[ids[0]][0] != start or offsets[ids[-1]][1] != end:
            raise ValueError("span is not aligned with token boundaries")
        tags[ids[0]] = labels.index("B-" + kind)
        for i in ids[1:]:
            tags[i] = labels.index("I-" + kind)
    return tags


def viterbi(logits, labels):
    """Find the maximum-score legal BIO path, even with shuffled label IDs."""
    if not len(logits):
        return []
    # O and B can follow any label. I-X can only follow B-X or I-X.
    states = range(len(labels))
    inside = {
        i: (labels.index("B-" + s[2:]), i) for i, s in enumerate(labels) if s.startswith("I-")
    }
    back = []
    for step, raw in enumerate(logits):
        row = [float(x) for x in raw]
        if len(row) != len(labels) or not all(map(math.isfinite, row)):
            raise ValueError("invalid BIO emissions")
        if step == 0:
            scores = [row[i] if i not in inside else -math.inf for i in states]
            continue
        best = max(states, key=scores.__getitem__)
        parents = [best] * len(labels)
        for i, allowed in inside.items():
            parents[i] = max(allowed, key=scores.__getitem__)
        scores = [row[i] + scores[parents[i]] for i in states]
        back.append(parents)
    path = [max(states, key=scores.__getitem__)]
    for parents in reversed(back):
        path.append(parents[path[-1]])
    return path[::-1]


def decode(offsets, tags, labels):
    """Special tokens must be removed before decoding."""
    spans = []
    for (a, b), tag in zip(offsets, tags, strict=True):
        label = labels[tag]
        if label == "O":
            continue
        if label.startswith("B-"):
            spans.append((a, b, label[2:]))
        else:
            spans[-1] = (spans[-1][0], b, label[2:])
    return spans


def span_metrics(expected, predicted):
    tp = fp = fn = exact = 0
    for gold, guess in zip(expected, predicted, strict=True):
        gold, guess = set(gold), set(guess)
        tp += len(guess & gold)
        fp += len(guess - gold)
        fn += len(gold - guess)
        exact += int(gold == guess)
    return {
        "precision": tp / max(1, tp + fp),
        "recall": tp / max(1, tp + fn),
        "f1": 2 * tp / max(1, 2 * tp + fp + fn),
        "exact": exact / max(1, len(expected)),
        "examples": len(expected),
        "tp": tp,
        "fp": fp,
        "fn": fn,
    }
