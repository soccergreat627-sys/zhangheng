"Experimental local selective routing and parallel number attribution. Not on the default graph."

import re

from engine.evidence.quantities import UNIT, words

UNITS = r"万元/人|元/人|个工作日|个自然日|千瓦时|万立方米|立方米|人次|小时|分钟|秒钟|学时|课时|人日|百分点|万千瓦|千瓦|公斤|千克|千米|百万元|千元|亿人|万人次|万元|千人|万张|万套|万人|万辆|万件|万次|万吨|间夜|户次|小组|个班|个点|学分|公里|公顷|平方千米|百人|个村|名额|元钱|周|季度|场次|人份|床位|班次|批次|毫升|公分|厘米|台|本|条|组|班|张|位|段|册|座|床|点|箱|瓶|笔|趟|桌|处|课|栋|包|头|块|根|种|间|支|页|次|把|袋|例|卷|艘|类|门|部|个|份|辆|套|期|面|人|场|架|轮|只|对|所|级|队|名|户|村|日|年|月|站|分|项|天|米|亩|秒|元|%|％"

RX = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?|[一二三四五六七八九十百千两]+)\s*("
    + "|".join(sorted(set((UNIT + "|" + UNITS).split("|")), key=lambda x: (-len(x), x)))
    + ")"
)


def unambiguous(query, text, value):
    """Duplicate predicate and unit with conflicting values needs a discriminating condition."""
    if not value:
        return ""
    q = words(query)
    options = []
    for clause in re.split("[。；，,;！？]", text):
        facts = list(RX.finditer(clause))
        if len(facts) != 1:
            continue
        f = facts[0]
        # Compare the qualifier words actually requested, not sentence position.
        key = (f[2], frozenset(q & words(clause[: f.start()] + clause[f.end() :])))
        options.append((key, f[0]))
    for key, actual in options:
        if actual == value and any(
            other == key and candidate != value for other, candidate in options
        ):
            return ""
    return value
