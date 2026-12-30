"Separate recall views from answer obligations. Keep the original question intact."

import re
from collections import Counter

import agent57 as base
import agent59 as earlier
from agent58 import extend
from memory59 import signal
from memory510 import remember
from plan import weight
from retrieve59 import WH, pools, split
from src.rag.workflow import halt

from zhangheng.search import compact


def partition(s, rt):
    task = rt.context.task
    baseplan = earlier.partition(s, rt)
    if baseplan.get("direct") or baseplan.get("status") or len(s["projects"]) > 1:
        return baseplan
    plan = baseplan["plan"]
    effective = s["effective"]
    independent = (
        len(plan) >= 3
        and all(WH.search(q) and len(signal(q)) >= 4 for p, q, a in plan)
        and not s["context"].get("subject")
        and not re.search("[、。]|同样|换成|说回|先看|分别", effective)
    )
    if independent:
        task.log("取证模式", "独立问题，按独立任务逐项校验")
        return baseplan
    c = dict(s["context"], flexible=True)
    task.log("取证模式", "分句仅用于找材料，依据完整问题识别实际问点。")
    return dict(baseplan, context=c)


def gather(s, rt):
    if not s["context"].get("flexible"):
        return earlier.gather(s, rt)
    task = rt.context.task
    idx = task.index
    project = s["projects"][0]
    plan = s["plan"]
    q = s["effective"]
    views = [item for item in plan if len(compact(item[1])) >= 2]
    # Whole sentence plus distinct local probes. The local probes can be incomplete on their own.
    if len(plan) > 1 or not views:
        views.append((project, q, s["context"].get("articles", [])))
    hint = s["context"].get("subject", "")
    if hint and not s["context"].get("articles"):
        views.append((project, hint[-62:] + " " + q[:95], []))
    groups = pools(dict(s, plan=views, prev_ids=[], context=dict(s["context"], subject="")), idx)
    ranking = {}
    votes = Counter()
    for i, seq in groups.items():
        for j, d in enumerate(seq):
            uid = d["id"]
            ranking[uid] = d
            votes[uid] += (1.05 if i < len(plan) else 0.8) / (2.8 + j)
    first = {}
    for j in range(4):
        for seq in groups.values():
            if j < len(seq):
                first.setdefault(seq[j]["id"], seq[j])
    for uid in sorted(ranking, key=lambda k: -votes[k]):
        first.setdefault(uid, ranking[uid])
    allowed = s["context"].get("articles", [])
    if allowed:
        first = {k: v for k, v in first.items() if idx.outline.by_id[k][1] in allowed}
    if not first:
        return halt("当前材料中没有与指定范围相符的内容。", intent="search")
    keys = list(first)
    for uid in s["prev_ids"][:3]:
        prev = idx.lookup.get(uid)
        if prev and prev["project"] == project and not allowed:
            if uid not in keys:
                keys.insert(min(4, len(keys)), uid)
            for off in [-1, 1]:
                near = idx.outline.neighbor(prev, off)
                if near and near["id"] not in keys:
                    keys.insert(min(8, len(keys)), near["id"])
    task.ranking.append(keys[:20])
    task.log("分路检索", f"{len(views)} 路，去重后 {len(keys)} 个候选")
    return dict(pools={0: [idx.lookup[i] for i in keys[:20]]})


__all__ = ["base", "extend", "remember", "split", "weight"]
