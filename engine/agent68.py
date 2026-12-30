import agent57 as base
import agent65 as old
import agent663 as prior
from agent61 import Work
from agent64 import Agent as Agent64
from agent65 import remember as base_memory
from intent68 import Grid as Tables
from intent68 import prefer_text, prioritize
from intent662 import Ledger
from memory65 import DEFAULT
from proof68 import parallel, previous, reconcile, validate
from reader67 import Protocol
from retrieve61 import expand
from revision66 import amend, axes_for
from revision661 import revise
from scope6 import commit as save_evidence
from scope67 import EDIT, GRID, STICK, trusted_history
from scope68 import Router as Resolver
from service510 import publish

from zhangheng.search import risky


class Store(prior.Store):
    def __init__(self, source, idx, path, budget=DEFAULT):
        self.source = source
        self.idx = idx
        self.budget = budget
        self.journal = Ledger(path, idx.revision, budget)
        self.router = Resolver(idx.catalog, idx, budget)
        self.tables = Tables(idx)


def remember(s, rt):
    patch = base_memory(s, rt)
    if patch.get("status") or len(patch.get("projects", [])) != 1:
        return patch
    mem = rt.context.store.journal.view
    p = patch["projects"][0]
    task = rt.context.task
    task.historic = trusted_history(mem, p)
    q = s["question"]
    c = patch["context"]
    edited = bool(EDIT.search(q))
    matrix = bool(
        GRID.search(q) or (task.historic or {}).get("grid") and (edited or STICK.search(q))
    )
    if matrix or (edited and len(q) > 15) or (parallel(q) and len(q) > 24):
        # Preserve the user's affirmative task even when the legacy modifier parser
        # would discard the text preceding the replacement operator.
        effective = patch["effective"].partition("，按顺序核对")[0]
        if edited or matrix or parallel(q):
            if "《" not in q and not risky(q) and not getattr(mem, "label", None):
                effective = q
        if not effective or risky(effective):
            return patch
        c.update(
            focus=effective,
            subject="",
            article="",
            articles=[],
            anchors=[],
            carry={},
            axes64=[],
            slots62=[],
            inherited62=False,
            edit62=edited,
        )
        c["recall64"].update(historyChars=0, reset=edited)
        patch.update(prev_ids=[], effective=effective, topics=[effective])
    else:
        patch = revise(amend(s, rt, patch), s, rt)
    hist = previous(task, patch["effective"])
    if hist:
        c["recall64"].update(
            historyChars=max(c["recall64"]["historyChars"], len(hist)),
            budget=rt.context.store.budget.hint,
        )
        c["ref67"] = task.historic["turn"]
    return patch


def gather(s, rt):
    patch = prior.gather(s, rt)
    if (
        not isinstance(rt.context.task.model, Protocol)
        or patch.get("status")
        or s["direct"]
        or not s["context"].get("flexible")
        or s["context"].get("articles")
    ):
        return patch
    task = rt.context.task
    pool = patch["pools"][0]
    task.grid = rt.context.store.tables.select(
        s["projects"][0], s["effective"], pool, getattr(task, "historic", None)
    )
    if not task.grid and prefer_text(s["effective"], pool, task.index):
        new = prioritize(pool, s["effective"], task.index)
        if new is not pool:
            patch["pools"] = {0: new}
            task.ranking[-1] = [d["id"] for d in new]
            task.log("正文覆盖", "按多个问点共同覆盖的原文优先")
    if task.grid:
        seq = [*task.grid["priority"], *(d for d, t, h in task.grid["records"]), *pool]
        ordered = list({d["id"]: d for d in seq}.values())
        patch["pools"] = {0: ordered}
        task.ranking[-1] = [d["id"] for d in ordered]
        task.log(
            "重建表格",
            "检索 " + str(len(task.grid["lines"])) + " 行，行标题、单位、复合列标题按坐标关联。",
        )
    return patch


def commit(s, rt):
    patch = save_evidence(s, rt)
    if patch.get("context"):
        c = patch["context"]
        task = rt.context.task
        c["encoding67"] = getattr(task, "attempt67", "direct")
        if getattr(task, "gridstate", None):
            c["grid67"] = task.gridstate
    return patch


def partition(s, rt):
    patch = old.partition(s, rt)
    if patch.get("status") or patch.get("direct") or len(s.get("projects", [])) != 1:
        return patch
    c = dict(patch.get("context", s["context"]))
    axes = c.get("axes64", []) or axes_for(s["effective"], [])
    c.update(axes64=axes, slots62=axes)
    patch["context"] = c
    return patch


__all__ = ["Agent64", "Work", "base", "expand", "publish", "reconcile", "validate"]
