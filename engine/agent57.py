"LangGraph for per-turn, revision-bound public evidence retrieval."

import re

from retrieve57 import retrieve, tasks
from src.rag.workflow import State, guard, halt
from src.rag.workflow import verify as check_legacy
from structure57 import ART

from zhangheng.search import risky


class Work(State, total=False):
    context: dict
    prev_ids: list
    plan: list
    pools: dict
    bound: dict
    pending: list
    flags: dict
    direct: bool


def intake(s, rt):
    # Resolve historical turn numbers only after the revision and reset boundaries are known.
    result = guard(s, rt)
    if result.get("intent") in ("replay", "export"):
        return dict(intent="search")
    return result


def partition(s, rt):
    plan = tasks(s)
    if not 1 <= len(plan) <= 8:
        return halt("请分批提问，每次最多八个问点。", "clarify", "search")
    task = rt.context.task
    task.log("拆解检索视角", f"{len(plan)} 路取证，保留完整用户问题")
    for _, q, a in plan:
        task.log("问点", q[:120] + " · " + ("、".join(a) or "全文范围"))
    direct = bool(
        len(plan) == 1
        and plan[0][2]
        and re.fullmatch(
            r"(?:请|能否|帮我|查阅|给我|查|读|看|查看|显示|列出|引用|原文|的|是|什么|内容|规定|有|一下|全文|怎么|写|说|了|具体|第|条|这|哪|些|讲|本|该|[，,：:\s])*",
            ART.sub("", s["effective"]),
        )
    )
    return dict(plan=plan, bound={}, pending=list(range(len(plan))), flags={}, direct=direct)


def gather(s, rt):
    task = rt.context.task
    pools = retrieve(s, task.index)
    flat = {}
    for r in range(12):
        for seq in pools.values():
            if r < len(seq):
                flat[seq[r]["id"]] = seq[r]
    task.ranking.append(list(flat))
    task.log("分路检索", f"{len(flat)} 段 · 命中明确条号时限制取证范围")
    if any(not rows for rows in pools.values()):
        return halt("在当前文件中未找到对应条款或足够的依据，请核对文件和条号。", intent="search")
    if s["direct"]:
        if len(pools[0]) >= 12:
            return halt("该条过长，请指定要核查的事项。", "clarify", "search")
        return dict(
            pools=pools,
            pending=[],
            bound={i: (d, 0, len(d["text"])) for i, d in enumerate(pools[0])},
        )
    return dict(pools=pools)


def render(s, task, check):
    refs = []
    lines = []
    for i, (d, a, b) in sorted(s["bound"].items()):
        j = 0 if s["direct"] else i
        p, q, arts = s["plan"][j]
        chap, art = task.index.outline.by_id[d["id"]]
        if (
            d["project"] != p
            or d not in s["pools"][j]
            or task.index.lookup.get(d["id"]) != d
            or risky(d["text"])
            or not 0 <= a < b <= len(d["text"])
            or (arts and art not in arts)
        ):
            raise ValueError("原文或条文范围不一致")
        if d not in refs:
            refs.append(d)
        n = refs.index(d) + 1
        if not check and task.cite(d) != n:
            raise ValueError("引用顺序异常")
        title = (p + " · " if len(s["projects"]) > 1 else "") + (q if len(s["plan"]) > 1 else "")
        src = d["text"][a:b]
        prefix = title + "　→　" if title else ""
        lines.append(prefix + src + f" [{n}]")
    if task.citations != [dict(d, n=i) for i, d in enumerate(refs, 1)]:
        raise ValueError("引用已变更")
    return "\n\n".join(lines)


def publish(s, rt):
    task = rt.context.task
    if not s["direct"] and len(s["bound"]) != len(s["plan"]):
        if "missing" in s["flags"].values():
            missing = "、".join(
                s["plan"][i][1][:64] for i, flag in s["flags"].items() if flag == "missing"
            )
            return halt(
                "现有原文不足以回答全部事项。缺少直接依据的问点为「" + missing + "」。",
                intent="search",
            )
        task.failures += 1
        return halt("模型摘录未能对齐原文，本轮不发布答案。", "invalid", "search")
    answer = render(s, task, False)
    c = s["context"].copy()
    c["anchors"] = [d["id"] for d in task.citations]
    arts = list(dict.fromkeys(task.index.outline.by_id[uid][1] for uid in c["anchors"]))
    c["articles"] = [a for a in arts if a]
    c["article"] = arts[0] if len(arts) == 1 else ""
    return dict(status="answered", answer=answer, context=c)


def verify(s, rt):
    if s.get("status") != "answered":
        return check_legacy(s, rt)
    task = rt.context.task
    if s["answer"] != render(s, task, True):
        raise ValueError("摘录校验失败")
    task.log("核对引用", f"{len(task.citations)} 段 · 所有摘录及版本已回查")
    return {}
