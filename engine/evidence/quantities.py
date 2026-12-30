"Source-local candidate scoring. No question bank or catalogue at import or inference."

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

UNIT = r"亿元|万元|元|万人次|人次|万人|人|万户|户|万家|家|万亩|亩|万平方米|平方米|平方公里|公顷|公里|千米|千瓦时|千瓦|万吨|吨|米|名|人份|个工作日|工作日|个自然日|自然日|日历天|个月|小时|分钟|秒|天|日|年|月|时|周岁|岁|次|辆|件|个|批|所|套|间|项|份|场|倍|分|级|%|％"

N = r"(?<![0-9.])(?:[0-9]+(?:[.][0-9]+)?|[零〇两一二三四五六七八九十百千万]+)"

VALUE = re.compile("(" + N + r")\s*(" + UNIT + r")")

ANGLE = re.compile(
    "至少|以上|不少于|不得低于|不低于|超过|起|最低|下限|大于|至多|以内|以下|不超过|不高于|最高|上限|小于|不足|不满"
)

LOW = re.compile("至少|以上|不少于|不得低于|不低于|起|最低|下限|大于")

POINTER = re.compile(
    "多少|哪[几类个]|几[个日月天人小时岁年元名户家]|上限|下限|多长|比例|金额|标准|期限|限额|时限|多久|几次|年限|数量|几成|多大|占比"
)


def norm(s):
    return re.sub("[^一-鿿a-z0-9%]", "", unicodedata.normalize("NFKC", s).lower())


@lru_cache(maxsize=9000)
def words(s):
    s = norm(s)
    return frozenset(s[i : i + n] for n in (2, 3, 4) for i in range(len(s) - n + 1))


def family(u):
    for pat, name in [
        ("元", "money"),
        ("时|日|月|年|天|分钟|秒", "time"),
        ("亩|公顷|平方", "area"),
        ("人|名", "people"),
        ("户", "household"),
        ("岁", "age"),
        ("％|%", "rate"),
    ]:
        if re.search(pat, u):
            return name
    return u


def want(q):
    s = unicodedata.normalize("NFKC", q)
    obs = re.findall(r"(?:多少|几|多长|以|按|单位为|几个)\s*(" + UNIT + ")", s)
    if obs:
        return family(obs[-1])
    for token, typ in [
        ("比例|占比|百分|率|几成", "rate"),
        ("费用|金额|钱|罚款|额度", "money"),
        ("多久|期限|时长|时限|时间|多长", "time"),
        ("人数|几位", "people"),
        ("面积", "area"),
        ("年龄", "age"),
    ]:
        if re.search(token, s):
            return typ
    return ""


def direction(s):
    vals = {1 if LOW.fullmatch(m[0]) else -1 for m in ANGLE.finditer(s)}
    return vals.pop() if len(vals) == 1 else 0


@dataclass(frozen=True)
class Fact:
    start: int
    end: int
    value: str
    unit: str
    local: str
    parent: str
    branch: str


def extract(text):
    result = []
    for sentence in re.finditer(r"[^。！？\n；;]+", text):
        inherited = ""
        parent = ""
        for piece in re.finditer("[^，,]+", sentence[0]):
            part = piece[0]
            offset = sentence.start() + piece.start()
            nums = list(VALUE.finditer(part))
            if not nums:
                parent = (parent + part)[-35:]
                continue
            for k, n in enumerate(nums):
                left = nums[k - 1].end() if k else 0
                right = nums[k + 1].start() if k + 1 < len(nums) else len(part)
                before = part[left : n.start()]
                after = part[n.end() : right]
                context = before + after[:10]
                result.append(
                    Fact(
                        offset + n.start(),
                        offset + n.end(),
                        n[0],
                        n[2],
                        context,
                        parent + inherited,
                        before[-8:] + after[:3],
                    )
                )
                if len(before) > 3:
                    inherited = before[-24:]
            if not parent:
                parent = part[:18]
    return result


def rank(query, text):
    options = extract(text)
    if not options:
        return []
    q = words(query)
    kind = want(query)
    freq = Counter(g for f in options for g in words(f.local))
    direct = direction(query)

    def score(f):
        here = q & words(f.local)
        hits = sum((len(t) - 1) / freq[t] for t in here)
        inherited = sum((len(t) - 1) for t in q & words(f.parent))
        angle = direction(f.branch)
        return round(
            hits
            + 0.25 * min(20, inherited)
            + (2 if kind == family(f.unit) else -6 if kind else 0)
            + (1.3 * direct * angle if direct else 0),
            5,
        )

    return sorted(((score(f), f) for f in options), key=lambda a: -a[0])


def repair(values, axes, records):
    """Resolve only locally verifiable mismatches in a shared paragraph. Require a distinct winner."""
    if not values or not all(isinstance(x, str) and x for x in values):
        return values
    fixed = list(values)
    for i, v in enumerate(values):
        if not re.fullmatch(N, v):
            continue
        matches = {m[0] for d, t, _ in records for m in VALUE.finditer(t) if m[1] == v}
        if len(matches) == 1 and not any(
            re.search(r"(?<![\d.])" + re.escape(v) + r"(?![\d.]|\s*(?:" + UNIT + "))", t)
            for d, t, _ in records
        ):
            fixed[i] = matches.pop()
    if len(axes) != len(fixed) or len(axes) < 2:
        return fixed
    for d, t, _ in records:
        shared = [i for i, x in enumerate(fixed) if x in t and VALUE.search(x)]
        if len(shared) < 2:
            continue
        proposed = {}
        for i in shared:
            x = fixed[i]
            axis = axes[i]
            if not VALUE.fullmatch(x) or not POINTER.search(axis):
                continue
            ranked = rank(axis, t)
            if len(ranked) < 2:
                continue
            score, f = ranked[0]
            if score < 4 or score - ranked[1][0] < 2.4:
                continue
            if family(f.unit) != family(VALUE.fullmatch(x)[2]):
                continue
            if f.value != x and len(words(axis) & words(f.local)) >= 2:
                proposed[i] = f.value
        other = [proposed.get(i, x) for i, x in enumerate(fixed)]
        if len(set(other)) >= len(set(fixed)):
            fixed = other
    return fixed
