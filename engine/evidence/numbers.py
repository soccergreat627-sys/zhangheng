"Reconcile a reader's proposed quantity with source offsets, not catalogue facts."

import re
import unicodedata

from engine.evidence.assignment import mobile_literal
from engine.evidence.exact import exact_quantity
from engine.evidence.quantities import UNIT
from engine.evidence.selection import UNITS as EXTRA_UNITS
from zhangheng.search import risky

UNITS = "|".join(
    sorted(
        set((UNIT + "|" + EXTRA_UNITS + "|亿元|万元|亿元以上|万人|亿|万|%|％").split("|")),
        key=lambda x: (-len(x), x),
    )
)

NUMBER = re.compile(r"(?<![\d.,，＋+\-−])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?!\d|\.\d)")

PREFIX = re.compile(
    r"(?:不超过|不得少于|不低于|不高于|不少于|大于|超过|至少|至多|最多|小于|低于|不满|约|达到|超|[≤≥＜＞<>])$"
)


def norm(x):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", x))


def numeric_witness(v, records):
    # Permit an omitted unit only when all occurrences agree. No unit conversion.
    nums = list(NUMBER.finditer(v))
    if len(nums) != 1 or len(v) > 40:
        return ""
    m = nums[0]
    amount = m[0]
    u = re.match(UNITS, v[m.end() :].lstrip())
    limit = PREFIX.search(v[: m.start()])
    found = set()
    for d, t, h in records:
        for hit in NUMBER.finditer(t):
            if hit[0] != amount:
                continue
            unit = re.match(r"\s*(?:" + UNITS + ")", t[hit.end() :])
            if not unit or u and norm(u[0]) != norm(unit[0]):
                continue
            if limit and not t[: hit.start()].endswith(limit[0]):
                continue
            if hit.start() and t[hit.start() - 1] in "-−+＋":
                continue
            end = hit.end() + unit.end()
            if end < len(t) and t[end] in "亿万元%" and not unit[0].endswith("元"):
                continue
            found.add(t[hit.start() : end])
    return next(iter(found)) if len(found) == 1 else ""


def located(v, t):
    if not v:
        return False
    for match in re.finditer(re.escape(v), t):
        i, j = match.span()
        if (
            v[0].isdigit()
            and i
            and (
                t[i - 1].isdigit()
                or t[i - 1] in ".．+-−＋"
                or (i > 1 and t[i - 1] == "," and t[i - 2].isdigit())
            )
        ):
            continue
        if (
            v[-1].isdigit()
            and j < len(t)
            and (t[j].isdigit() or t[j] in ".．" and t[j + 1 : j + 2].isdigit())
        ):
            continue
        return True
    return False


def propose(pieces, records, q):
    output = []
    for v in pieces:
        if not isinstance(v, str) or risky(v):
            return []
        raw = v
        v = mobile_literal(v, records)
        if not v:
            v = raw
        v = exact_quantity(v, records, q)
        if not any(located(v, t) for d, t, h in records):
            alt = numeric_witness(v, records)
            if alt:
                v = alt
            else:
                split = [x.strip() for x in re.split("[、，,；;]", v)]
                if len(split) > 1 and all(
                    len(x) >= 2 and any(located(x, t) for d, t, h in records) for x in split
                ):
                    output.extend(split)
                    continue
                return []
        # A literal list of independent amounts can arrive as a single model item.
        if len(pieces) == 1 and len(list(NUMBER.finditer(v))) >= 2:
            parts = re.split(r"[，；、;]|(?<!\d),|(?<=年)[和及]", v)
            if len(parts) > 1 and all(
                len(list(NUMBER.finditer(x))) == 1 and len(x.strip()) >= 2 for x in parts
            ):
                output.extend(p.strip() for p in parts)
                continue
        output.append(v)
    return output
