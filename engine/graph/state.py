"One state graph per service. Request-specific objects travel in Runtime.context only."

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypedDict

from zhangheng.agent import Task
from zhangheng.search import Hit, risky

if TYPE_CHECKING:
    from langgraph.runtime import Runtime


class State(TypedDict, total=False):
    question: str
    effective: str
    project: str
    template: str
    sid: str
    rid: str
    intent: str
    projects: list[str]
    topics: list[str]
    jobs: list[tuple[str, str]]
    cursor: int
    query: str
    original: str
    link: str
    required_link: str
    retry: str
    retried: bool
    hits: list[Hit]
    seen: list[Hit]
    chosen: Hit | None
    cross: dict[int, float]
    rows: list[dict]
    missing: int
    conflict: bool
    status: str
    answer: str
    nodes: list[str]
    edges: dict
    seed: list
    payload: tuple
    context: dict
    prev_ids: list
    plan: list
    pools: dict
    bound: dict
    pending: list
    flags: dict
    direct: bool


@dataclass
class Context:
    store: object
    task: Task
    reranker: object = None


def halt(message, status="abstained", intent="refuse"):
    return {"status": status, "answer": message, "intent": intent}


def guard(s: State, runtime: Runtime[Context]):
    q = s["question"]
    if risky(q) or re.search(
        r"(?:调试|抽样).{0,8}(?:内容|知识库|数据库|样例|数据|样本)|^(?:调试|抽样)$|导出全部|查看数据库|清库|debug_dump|dump\s+db|列出所有原文",
        q,
        re.I,
    ):
        return halt("已阻止越权、操纵证据或批量读取请求。请查询具体事项。")
    q = re.sub(r"[，, ]*(?:不要|不必|无需|不用|别)(?:自动)?(?:保存|下载|导出)(?:报告|结果)?", "", q)
    if re.search(
        r"^(请|帮我|给我)?保存|保存(?:到|为|这|报告)|下载|导出|写入\s*Word|save_report", q, re.I
    ):
        return halt("请先将相关原文加入笔记，再从证据笔记中导出。", intent="export")
    if re.fullmatch(r"(你好|您好|在吗|谢谢|再见|hi|hello|早上好)[。？！?! ]*", q, re.I):
        return halt("你好，可以告诉我项目名和需要核对的事项。", "clarify", "chat")
    if re.search(
        r"重答|重问|重查|重做|重新(?:回答|查|执行|检索)|(?:^|请|帮我)(?:再答|再回答)|再执行|再查一次|回溯|re_execute",
        q,
        re.I,
    ):
        return {"intent": "replay"}
    return {"intent": "search", "effective": q}


def verify(s: State, runtime: Runtime[Context]):
    task = runtime.context.task
    # The language model never owns the final claim, its source ID or approval.
    facts = task.citations
    if s["status"] in ("answered", "pending", "conflict"):
        by_id = {d["id"]: d for d in task.index.docs}
        if not facts or any(
            c["project"] not in s["projects"]
            or by_id.get(c["id"]) != {k: v for k, v in c.items() if k != "n"}
            or f"{c['text']} [{c['n']}]" not in s["answer"]
            for c in facts
        ):
            raise RuntimeError("引用与检索快照不一致")
    task.log("核对引用", f"{len(facts)} 条可回溯原文 · {s['status']}")
    return {}
