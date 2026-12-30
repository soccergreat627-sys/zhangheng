"Resolve a single-file workspace first. State carries provenance, not prior answers."

import re
from collections import Counter

from engine.documents.articles import BOUND, TURN, history_frames, identify_names
from engine.documents.coordinates import evidence
from engine.evidence import resolution
from engine.evidence.conditions import facts
from engine.memory.references import FIRST, OTHER, signal
from engine.memory.titles import ORD, narrow
from engine.models.settings import require
from engine.routing.signals import HERE_REF, MOVE
from zhangheng.search import compact, grams

NEG = re.compile(r"并非|不是|别(?:看|查|问)|不用(?:管|看)|不要(?:管|看|查)|不(?:是说|问|看|谈|管)")

RESET = re.compile(
    "改成|改为|更正|弄错|搞错|说错|看错|改口|不对|其实|实际|换成|重新|不是|别管|不要|假设|如果|改问"
)

LINK = re.compile(
    r"继续|刚才|前面|再看|另外|上次|最早|最初|说回|回去|回到|改问|换(?:到|回)|切(?:到|回)|转到|那份|那边|那个|那一|原来|之前|先前|刚刚|回头|刚说"
)

IGNORE = re.compile(
    "管理|工作|办法|细则|实施|规定|通知|制度|有关|试行|暂行|办法|方案|政策|标准|项目|要求|条件|流程|材料|时间|方式"
)


def keys(text):
    return {
        w for t in IGNORE.split(compact(text)) for w in grams(t) if len(w) > 1 and not w.isdigit()
    }


def vote(text, projects):
    q = keys(text)
    sets = {p: keys(p) for p in projects}
    freq = Counter(w for s in sets.values() for w in s)
    scores = sorted(
        [(sum(1 for w in q & ws if freq[w] == 1), p) for p, ws in sets.items()], reverse=True
    )
    if len(scores) < 2 or not scores[0][0] or scores[0][0] == scores[1][0]:
        return None
    return scores[0][1]


def contrast(rest, projects):
    neg = NEG.search(rest)
    if not neg:
        return None
    a = neg.end()
    m = re.search("(?:而是|改问|问的是|换成|说的是|[，,；;。？！])", rest[a:])
    if not m:
        return None
    old = vote(rest[a : a + m.start()], projects)
    new = vote(rest[a + m.end() :], projects)
    return new if new and old and old != new else None


def remember(s, rt):
    task = rt.context.task
    idx = task.index
    q = s["question"].strip()
    patch = resolution.remember(s, rt)
    if getattr(task.model, "drop", "") == "memory":
        return patch
    hist, n = history_frames(rt.context.store, s["sid"], idx.revision)
    if not hist or patch["context"].get("origin") == "clear":
        return patch
    names, rest, unknown = identify_names(q, idx)
    prev = hist[-1]
    files = list(dict.fromkeys(f["project"] for f in hist))
    directed = (
        names
        or unknown
        or TURN.search(rest)
        or ORD.search(rest)
        or FIRST.search(rest)
        or OTHER.search(rest)
        or BOUND.search(rest)
        or re.search("上一条|下一条|重答|上上轮|上一轮|第.{1,4}个|清空|清除|忘掉|对照|比较", rest)
    )
    if len(files) > 1 and not directed:
        target = contrast(rest, files)
        if not target and HERE_REF.search(rest) and not MOVE.search(rest):
            target = prev["project"]
        if not target and LINK.search(rest):
            target = vote(rest, files)
        if (
            not target
            and not MOVE.search(rest)
            and re.search(
                r"(?:刚才|刚刚|方才|上面|刚)(?:说|提|查|讲|列|问|看|谈|算|提到|说到)?的?(?:那个|这个|那项|这项|那条|这条)",
                rest,
            )
        ):
            target = prev["project"]
        if target and patch.get("projects") != [target]:
            anchor = next(f for f in reversed(hist) if f["project"] == target)
            patch = narrow(anchor, rest, n, prev)
            task.log("范围复核", f"根据改口或文件指代回查第 {anchor['turn']} 轮，{target}")
    c = patch["context"]
    project = c.get("project")
    if not project or len(patch.get("projects", [])) != 1:
        return patch
    based = c.get("based_on")
    anchor = next(
        (f for f in reversed(hist) if f["project"] == project and f["turn"] == based), None
    )
    fresh = bool(RESET.search(rest) or names)
    if fresh:
        c["carry"] = {}
        if RESET.search(rest):
            patch["prev_ids"] = []
        task.log("条件更新", "重置上轮数值与候选锚点，仅本轮条件有效")
    elif anchor and (
        len(signal(rest)) <= 12 or re.search("该|这|那|其|同样|上面|那种|前者|后者|还是", rest)
    ):
        c["carry"] = {
            k: v
            for k, v in anchor.get("slots", {}).items()
            if k in ("topic", "actor", "observed", "conditions") and v
        }
    return patch


def commit(s, rt):
    if s.get("status") != "answered" or len(s.get("projects", [])) != 1:
        return {}
    c = dict(s["context"])
    task = rt.context.task
    idx = task.index
    q = s["effective"]
    actor = []
    conditions = []
    traces = []
    for d in task.citations:
        m = evidence(idx, d)
        traces.append(m)
        require(d["project"] == c["project"], "状态与引用文件不一致")
        if getattr(task.model, "drop", "") == "ner":
            continue
        for kind, t in m.get("terms", []):
            if kind == "SUBJECT" and t in q and len(t) <= 28:
                actor.append(t)
            if kind in ("CONDITION", "EXCEPTION") and t in q:
                conditions.append(t)
    observed = facts(q)
    c["slots"] = dict(
        file=c["project"],
        topic=q[-84:],
        actor=list(dict.fromkeys(actor))[:3],
        observed=observed,
        conditions=conditions[:3],
        turn=c["turn"],
    )
    c["evidence"] = traces
    task.log("记录来源", f"第 {c['turn']} 轮 · {len(traces)} 个原文位置，引用限本次版本")
    return dict(context=c)
