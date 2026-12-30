"Source certificates for quantities. No unit conversions and no free-text substitution."

import re
import unicodedata
from decimal import Decimal, InvalidOperation

from engine.evidence.quantities import family, want
from engine.evidence.selection import RX

SEP = re.compile(r"[、，,；;]\s*")

JOIN = re.compile(r"^(?:[、，,]|[~—至～到-]|以及|及|与|和|或){1,2}$")

NUM = re.compile(r"(?<![\d.,，+＋\-−])(\d+(?:[.．]\d+)?)(?![.\d])")


def values_of(t):
    # An unsigned query does not license detaching the sign in the source or the
    # decimal part after a separator. Keep amounts, percentages and counts distinct.
    for m in RX.finditer(t):
        if m.start() and t[m.start() - 1] in "+-−＋.．":
            continue
        if m.start() > 1 and t[m.start() - 1] in ",，" and t[m.start() - 2].isdigit():
            continue
        try:
            v = Decimal(unicodedata.normalize("NFKC", m[1]))
        except InvalidOperation:
            continue
        yield v, unicodedata.normalize("NFKC", m[2]), m


def contained(v, rows):
    return v and any(v in t for d, t, h in rows)


def exact_quantity(v, rows, q):
    if contained(v, rows):
        return v
    unit = ""
    val = None
    match = RX.fullmatch(v)
    if match:
        unit = unicodedata.normalize("NFKC", match[2])
        try:
            val = Decimal(unicodedata.normalize("NFKC", match[1]))
        except InvalidOperation:
            return v
    elif NUM.fullmatch(v):
        try:
            val = Decimal(unicodedata.normalize("NFKC", v))
        except InvalidOperation:
            return v
    if val is None:
        return v
    possible = set()
    for _, t, _ in rows:
        for n, u, m in values_of(t):
            if val != n or unit and u != unit:
                continue
            if not unit and want(q) not in ("", family(u)):
                continue
            possible.add(m[0])
    return next(iter(possible)) if len(possible) == 1 else v


def complete(values, axes, rows):
    """Make each item independently bindable; no truncation to a requested count."""
    if not all(isinstance(v, str) and v for v in values):
        return values
    current = []
    for k, v in enumerate(values):
        query = axes[k] if len(axes) == len(values) else ""
        v = exact_quantity(v, rows, query)
        if not contained(v, rows) and SEP.search(v):
            small = [z.strip() for z in SEP.split(v)]
            if 2 <= len(small) <= 6 and all(len(z) >= 2 and contained(z, rows) for z in small):
                current.extend(small)
                continue
        current.append(v)
    if len(current) > len(axes) and axes:
        # Reconnect adjacent split literals only across a literal source connector.
        while len(current) > len(axes):
            bridges = []
            for k, (l, r) in enumerate(zip(current, current[1:])):
                if not l or not r or len(l) + len(r) > 54:
                    continue
                pat = re.compile(re.escape(l) + r"(.{1,2}?)" + re.escape(r))
                merged = {m[0] for _, t, _ in rows for m in pat.finditer(t) if JOIN.fullmatch(m[1])}
                if len(merged) == 1:
                    bridges.append((k, merged.pop()))
            if len(bridges) != 1:
                break
            i, v = bridges[0]
            current[i : i + 2] = [v]
    return current


def support(value, rows):
    if not value or not re.fullmatch(r"\d+(?:\.\d+)?", value):
        return value
    options = set()
    bare = False
    for _, t, _ in rows:
        counts = {m.start(): m[0] for n, u, m in values_of(t) if m[1] == value}
        for a in re.finditer(r"(?<![\d.\-+−])" + re.escape(value) + r"(?![\d.])", t):
            if a.start() not in counts:
                bare = True
            else:
                options.add(counts[a.start()])
    if not bare and len(options) == 1:
        return options.pop()
    return value
