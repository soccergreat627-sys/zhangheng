"""Validate candidate spans and retain unresolved obligations."""

import agent511 as parent
from guard512 import conforms, literal, remember, resolve_yes_no


def validate(s, rt):
    if not s.get("payload"):
        return {}
    values, needs, rows = s["payload"]
    repaired = []
    for i, value in enumerate(values):
        topic = needs[i] if len(needs) == len(values) else s["effective"]
        revised = literal(value, rows)
        if len(needs) == len(values) or len(values) == 1:
            revised = resolve_yes_no(topic, revised, rows)
        if revised != value:
            rt.context.task.log("原文复核", f"第{i + 1}项恢复来源中的表述")
        repaired.append(revised)
    result = parent.validate(dict(s, payload=(repaired, needs, rows)), rt)
    if result.get("bound") and (len(result["plan"]) == len(needs) or len(result["plan"]) == 1):
        for i, hit in result["bound"].items():
            q = needs[i] if len(needs) == len(result["plan"]) else s["effective"]
            if not conforms(q, hit):
                rt.context.task.log("拦截", f"第{i + 1}项与明确请求的属性不匹配")
                return dict(bound={}, flags={0: "missing"}, pending=[])
    return result


__all__ = ["remember"]
