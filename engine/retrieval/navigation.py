"""Navigate neighboring articles without assuming consecutive source rows."""

import re

from engine.documents.articles import CHAPTER, START_ART, history_frames, tag
from engine.graph import publishing
from engine.graph.state import halt

MOVE = re.compile(
    r"^(?:(?:请|帮我|查|查看|显示|翻到|转到|看|阅读|读|再看|切换到)\s*)*(上一条|下一条)(?:的|具体|原文|内容|全文|条文|是什么|呢|怎么写|规定了什么|说了什么|\s)*$"
)


def partition(s, rt):
    p = s["context"]["project"]
    move = MOVE.fullmatch(s["effective"])
    if not move:
        return publishing.partition(s, rt)
    frames, _ = history_frames(rt.context.store, s["sid"], rt.context.task.index.revision)
    if not frames or not frames[-1]["article"] or not p or frames[-1]["project"] != p:
        return halt("请先选定一个条文，再按顺序翻阅。", "clarify", "memory")
    cur = frames[-1]["article"]
    doc = next((x for x in rt.context.task.index.catalog if x["project"] == p), None)
    if not doc:
        return halt("当前文件不可查。", "clarify", "memory")
    # Use the complete source order including paragraphs quarantined during indexing.
    parts = rt.context.store.document(doc["source"])
    order = [tag(m) for r in parts if (m := START_ART.match(r["text"]))]
    if order.count(cur) != 1:
        return halt("原文条号不唯一，请指明要浏览的条文。", "clarify", "memory")
    n = order.index(cur) + (-1 if move[1] == "上一条" else 1)
    if n < 0 or n >= len(order):
        return halt("已经到达这份文件的条文边界。", "clarify", "memory")
    article = order[n]
    c = dict(s["context"], article=article, articles=[article], based_on=frames[-1]["turn"])
    patch = publishing.partition(dict(s, effective=article + "原文", context=c), rt)
    return dict(patch, context=c, direct=True)


def gather(s, rt):
    result = publishing.gather(s, rt)
    if not s["direct"] or result.get("status"):
        return result
    rows = result["pools"][0]
    if not rows:
        return halt("该条没有可用原文。", intent="search")
    originals = rt.context.store.document(rows[0]["source"], rows[0]["version"])
    unique = []
    active = ""
    for x in originals:
        m = START_ART.match(x["text"])
        if m:
            active = tag(m)
        elif CHAPTER.match(x["text"]) and len(x["text"]) < 96:
            active = ""
        if active in s["plan"][0][2]:
            unique.append((x["locator"], x["text"]))
    if unique != [(d["locator"], d["text"]) for d in rows]:
        return halt("当前可查片段不覆盖完整条文，请打开原文件核对。", intent="search")
    return result
