"""Recover unambiguous literal evidence."""

import re
from difflib import SequenceMatcher

from engine.documents.articles import TURN, history_frames, identify_names, number
from engine.evidence.spans import operative
from engine.memory import references
from engine.memory.titles import ORD, narrow
from engine.memory.titles import remember as route
from zhangheng.search import compact, grams

SWITCH = re.compile(
    r"(?:切换到|切回|转到|转回|换回|跳回|回到|再看|换到|切到|返回|回去看|说回|翻回)([^，,。？?；;：:\n]{1,28})"
)

REF = re.compile(r"那(?:份|篇|部|个文件)|原(?:文件|通知|办法)|前一(?:个|份|篇)|上一个文件")


def remember(s, rt):
    task = rt.context.task
    q = s["question"]
    idx = task.index
    cue = SWITCH.search(q)
    if not cue:
        return route(s, rt)
    named, rest, unknown = identify_names(q, idx)
    if (
        named
        or unknown
        or TURN.search(q)
        or ORD.search(q)
        or references.FIRST.search(q)
        or references.OTHER.search(q)
    ):
        return route(s, rt)
    hist, n = history_frames(rt.context.store, s["sid"], idx.revision)
    if not hist:
        return route(s, rt)
    current = hist[-1]["project"]
    phrase = cue[1]
    names = list(dict.fromkeys(h["project"] for h in hist))
    key = references.signal(REF.sub("", phrase)).strip("的里")

    def strength(p):
        title = compact(idx.names.get(p, p))
        shared = set(grams(key)) & set(grams(title))
        length = SequenceMatcher(None, key, title, autojunk=False).find_longest_match().size
        return len(shared) + max(0, length - 1)

    strength_by = sorted([(strength(p), p) for p in names], reverse=True)
    first, which = strength_by[0]
    margin = first - (strength_by[1][0] if len(names) > 1 else 0)
    target = None
    if first >= 2 and margin >= 2:
        target = which
    elif (
        REF.search(phrase)
        and len(names) == 2
        and re.search("回|切换|换到|转到", cue[0])
        and first == 0
    ):
        target = next(p for p in names if p != current)
    elif REF.search(phrase) and len(names) > 1:
        return dict(
            status="clarify",
            answer="多份材料都有类似线索，请指定文件名或第几轮。",
            intent="memory",
            context=dict(turn=n, project="", origin="clarify", based_on=0),
        )
    if target is None:
        return route(s, rt)
    h = next(h for h in reversed(hist) if h["project"] == target)
    task.log("会话定位", f"第 {n} 轮 · 回查第 {h['turn']} 轮的文件 · {target}")
    return narrow(h, rest, n, hist[-1])


NUM = re.compile(
    r"(?<![\d.零〇一二三四五六七八九十百千万两])([0-9]{1,5}|[零〇一二三四五六七八九十百千两]{1,8})\s*(个工作日|工作日|小时|分钟|个月|学期|日|天|年|个月|月|万元|元|家|人|名|岁|项|次|份|分|%|％)"
)


def literal(value, rows):
    if type(value) != str:
        return value
    value = value.strip()
    if not value:
        return value
    if any(value in t for d, t, h in rows):
        return value
    m = NUM.fullmatch(value)
    if not m:
        return value
    n = number(m[1])
    units = m[2]
    options = set()
    for doc, t, shown in rows:
        for other in NUM.finditer(t):
            if other[2] == units and number(other[1]) == n:
                options.add(other[0])
    if len(options) != 1:
        return value
    return next(iter(options))


DIMS = [
    (
        r"几点(?:钟|[前后]|开始|结束|下|上|开|关|报|$)|几时几分|几点到几点",
        r"(?:\d{1,2}\s*[:：]\s*\d{2}|[\d零一二三四五六七八九十两]+\s*[点时])",
    ),
    (r"多少(?:个)?(?:工作日|自然日)|多少天|几天|几日内", r"(?:日|天|当场|即时|立即|当天)"),
    (r"多少(?:万|亿)?元|多少钱", r"(?:元|人民币|块|%|％|比例|倍|实报|据实|免费|免收|不收)"),
    (r"百分之多少|多少[％%]", r"(?:[%％]|百分之|分之|[0-9]+/[0-9]+|比例|成)"),
    (r"电话(?:号码)?(?:是|为|有)?多少|号码是什么", r"\d[\d\s-]{4,}\d"),
    (r"(?:网址|链接)(?:是什么|在哪|多少|给|发|$)", r"(?:https?://|www\.|\.[a-zA-Z]{2,})"),
]


def conforms(q, hit):
    d, a, b = hit
    l, h = operative(d["text"], a, b)
    clause = d["text"][l:h]
    checks = [expect for trigger, expect in DIMS if re.search(trigger, q.strip(" ？?。"))]
    if len(checks) != 1:
        return True
    return bool(re.search(checks[0], clause))


def resolve_yes_no(topic, value, rows):
    """A yes/no paraphrase cannot stand alone. Require an unambiguous original
    clause with a matching action and polarity. Returns a literal, never generated text.
    """
    if value not in ("不能", "不可以", "不允许", "不得", "不可", "不行", "禁止", "不需要", "无需"):
        return value
    if not re.search("可|能|行|允许|是否|吗|么|需|不", topic):
        return value
    negative = (
        "无需|无须|不需|不必"
        if value in ("不需要", "无需")
        else "不允许|不可|不得|不能|禁止|严禁|不得以"
    )
    key = set(grams(compact(topic)))
    options = set()
    for d, t, _ in rows:
        for part in re.split("[。；;!?！？\\n]", t):
            for m in re.finditer(negative, part):
                phrase = re.split("[，,]", part[m.start() :], 1)[0]
                words = set(grams(compact(part[m.end() : m.end() + 30])))
                if words & key and len(phrase) <= 64 and phrase in d["text"]:
                    options.add(phrase)
    return next(iter(options)) if len(options) == 1 else value
