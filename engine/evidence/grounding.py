"""Check candidate answers against source spans before local repair."""

import re
from time import perf_counter

from engine.evidence import filtering
from engine.evidence.assignment import resolve
from engine.evidence.conditions import facts
from engine.evidence.exact import support
from engine.evidence.fields import align
from engine.evidence.filtering import categories, guard
from engine.evidence.limits import restrict
from engine.evidence.values import literals
from engine.evidence.verification import recover
from engine.models.settings import require
from engine.retrieval.addresses import project_line
from engine.retrieval.expansion import bundle
from zhangheng.search import risky


def read_spans(s, rt, wide=False):
    task = rt.context.task
    groups, records, needs = bundle(s, rt, wide)
    if not records:
        return dict(bound={}, pending=[], flags={0: "missing"})
    c = s["context"]
    q = s["effective"]
    axes = c.get("question_facets", [])
    if not wide and not c.get("is_correction") and len(records) >= 7:
        chosen = restrict(records, q, axes, task, wide)
        if len(chosen) < len(records):
            records = chosen
            groups["资料"] = {"原文": [x[2] for x in records]}
            loc = getattr(task.model, "local", None)
            if getattr(loc, "audit", None):
                loc.audit[-1]["shown"] = [project_line(d) for d, _, _ in records]
    if wide:
        groups["逐项核对"] = needs
    if 1 < len(axes) <= 6 and sum(map(len, axes)) < 145 and all(not risky(a) for a in axes):
        if c.get("inherited_facets") or ("、" in q and len(needs) < len(axes)):
            groups["待核对问项"] = axes
    if categories(q) or facts(q) or re.search("除外|例外|前提|分别|不适用", q):
        groups["核验"] = (
            "主体、档次和适用范围一致才取值，区分上下限与例外。相同数字逐项找各自依据。"
        )
    if c.get("is_correction"):
        groups["改口"] = "只回答更新后的主体和条件。"
    start = perf_counter()
    task.calls += 1
    values, used = task.model.transact("ground", q, groups)
    used = task.record_usage(used)
    task.log("条件复核" if wide else "逐项取证", f"{len(records)} 段 · {used} token", start)
    if not values:
        return dict(flags={0: "missing" if values == [] else "invalid"}, bound={}, pending=[])
    values = [recover(value, records) for value in values]
    if all(isinstance(v, str) and v for v in values):
        values = [support(v, records) for v in values]
        assignment = align(values, needs, records)
        if assignment != values:
            task.log("同段对齐", "同段独立条件词和单位唯一匹配，交由原文绑定器复验")
            values = assignment
    return dict(
        flags={},
        bound={},
        pending=[],
        pools={0: [r[0] for r in records]},
        payload=(values, needs, records),
    )


def attribute(s, rt):
    if not s["context"].get("flexible"):
        return filtering.attribute(s, rt)
    return read_spans(s, rt)


def checked(s, rt, retry):
    # A local second interpretation cannot add passages or suppress a refusal.
    result = resolve(s, rt, retry)
    if (
        not result.get("bound")
        and s.get("payload")
        and result.get("flags", {}).get(0) == "incomplete"
    ):
        values, needs, records = s["payload"]
        verified = literals(values, needs, records)
        if verified != values and all(
            isinstance(v, str) and v and any(v in t for _, t, _ in records) for v in verified
        ):
            proposal = resolve(dict(s, payload=(verified, needs, records)), rt, False)
            if proposal.get("bound"):
                rt.context.task.log("逐项复核", "恢复原文数值格式或并列项，经同一绑定器重新通过")
                result = proposal
    return guard(s, rt, result)


def validate(s, rt):
    if not s["context"].get("flexible"):
        return filtering.validate(s, rt)
    return checked(s, rt, True)


def reconcile(s, rt):
    if not s["context"].get("flexible"):
        return filtering.reconcile(s, rt)
    task = rt.context.task
    require(task.calls == 1, "复核次数异常")
    wide = dict(s, pools={0: [task.index.lookup[i] for i in task.ranking[-1]]})
    patch = read_spans(wide, rt, True)
    if patch.get("payload"):
        patch.update(checked(dict(wide, **patch), rt, False))
    patch["pending"] = []
    return patch
