"Amend the user-requested predicates, never propagate an answer as a premise."

import re

from engine.evidence.filtering import categories
from engine.evidence.quantities import VALUE
from engine.memory.slots import REVISE, fields
from engine.routing.references import EDIT, scrub
from zhangheng.search import risky

REPAIR = re.compile(
    "口误|笔误|搞反|记反|写反|说反|漏[写看打读]|弄混|记混|搞混|纠正|刚才.{0,8}错|上[次轮].{0,8}错|错[了啦]|说岔|改[问看为成用按]|更新[成为]|应为|应[该当]是|不对|等等|说的是|指的是|更正|重来|改口|要[问写查看]的是"
)

PROLOGUE = re.compile(
    r"^(?:[嗯啊哎]|我|[上前]一?[问轮次]|这次|刚刚|前面|刚才|等一下|等等|抱歉|弄错了?|说错了?|搞反了?|口误|笔误|不对|更正一下|更正|纠正一下|我是说|实际是|要[问写查看]的是|[，。,;；\s])+"
)

ASK = re.compile(
    "谁|哪个|哪一|什么|多少|多久|几[小时人个月天日家名份次级元]|何时|是否|能否|多长|有无|怎么|哪些|多大|何处|怎样|吗$|如何|比例|费用"
)

SELECT = re.compile(r"第([一二三四五六七八1-8])(?:项|个|问|条问题|处|列)")


def axes_for(text, current):
    # When every clause is interrogative, use the user's literal order, not retrieval probes.
    split = [x.strip() for x in re.split(r"[，。；？！、,;?!]", text) if x.strip()]
    parts = [x for x in split if ASK.search(x)]
    if any(re.search("各[自是需占要为有]|分别|依次", x) for x in split) and len(current) >= 2:
        return current
    if 2 <= len(parts) <= 6 and len(parts) > len(current) and not any(risky(x) for x in parts):
        return parts
    return current


def query_tail(axis):
    a = scrub(axis)
    match = re.search(
        r"由?谁|哪个部门|哪家机构|由哪|要?多久|如何|几个人|多少[万元天人户家次]|几[个天小时月年日人份次]|是否|能否|什么时候",
        a,
    )
    if not match:
        return ""
    if match.start() <= 2:
        return a
    # Retain complement for nominal questions, suppress old explicit observations.
    return a[match.start() :]


def amend(s, rt, patch):
    m = rt.context.store.journal.view
    c = patch["context"]
    q = s["question"]
    text = patch.get("effective", "")
    prev = getattr(m, "selected", None)
    if not prev or prev["project"] != c["project"] or not text:
        return patch
    # A reference to an earlier discussion may contain interrogative words of its own.
    split = re.split("[。；;]", text, 1)
    if (
        len(split) == 2
        and re.search("回到|那一?[本份部]|之前|前面|以前|当时|上次|第.{1,4}轮", split[0])
        and ASK.search(split[1])
        and (
            not ASK.search(split[0])
            or re.search("谈到|提到|之前问|讨论|哪一份|回到那|说的那", split[0])
        )
    ):
        text = split[1].strip()
    changed = bool(c.get("is_correction") or REPAIR.search(q) or REVISE.search(q) or EDIT.search(q))
    conflicting = bool(
        categories(text)
        and categories(prev["focus"])
        and not categories(text) & categories(prev["focus"])
    )
    if changed or conflicting:
        patch["prev_ids"] = []
        c.update(subject="", carry={}, anchors=[], is_correction=True)
        if not c.get("inherited_facets"):
            c["recall"].update(historyChars=0, reset=True)
        text = PROLOGUE.sub("", text) or text
        if changed and not c.get("inherited_facets") and not ASK.search(text) and len(text) <= 42:
            axes = prev.get("question_facets", []) or fields(prev.get("focus", ""), [])
            which = SELECT.search(q)
            slot = 0 if len(axes) == 1 else None
            if which:
                slot = (
                    int(which[1]) - 1 if which[1].isdigit() else "一二三四五六七八".index(which[1])
                )
            if slot is not None and slot < len(axes):
                tail = query_tail(axes[slot])
                if (
                    tail
                    and len(tail) <= rt.context.store.budget.focus
                    and not risky(tail)
                    and not VALUE.search(tail)
                ):
                    text += "，" + tail
                    c["recall"].update(
                        historyChars=len(tail),
                        budget=rt.context.store.budget.focus,
                        ref=prev["turn"],
                    )
                    c["based_on"] = prev["turn"]
        rt.context.task.log("修订追问", "仅保留可定位问项，旧证据、档次与答案不作当前事实。")
    elif (
        ASK.search(text)
        and len(text) >= 16
        and not re.search(
            "其中|那个|这[类个种项些条]|[前后]者|仍[然旧]|同[样一]|上述|原[来先]|也是|它|这个呢|那[种些项]|那[一二三四五六七八]项",
            text,
        )
    ):
        c["subject"] = ""
        c["carry"] = {}
        c["recall"].update(historyChars=0)
        patch["prev_ids"] = []
    if text != patch["effective"] and text and not risky(text):
        c["focus"] = text
        patch.update(effective=text, topics=[text])
    return patch
