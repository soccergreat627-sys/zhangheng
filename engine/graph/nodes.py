from engine.documents.articles import article_ids
from engine.evidence.filtering import gather as gather_candidates
from engine.evidence.inference import parallel, previous
from engine.graph.followup import partition as split_question
from engine.graph.followup import remember as base_memory
from engine.memory.conditions import amend, axes_for
from engine.memory.corrections import revise
from engine.memory.scope import commit as save_evidence
from engine.models.reader import Protocol
from engine.routing.intent import label
from engine.routing.history import EDIT, GRID, STICK, prior_predicate, trusted_history
from engine.tables.columns import prefer_text, prioritize
from zhangheng.search import risky


def remember(s, rt):
    patch = base_memory(s, rt)
    if patch.get("status") or len(patch.get("projects", [])) != 1:
        return patch
    mem = rt.context.store.journal.view
    p = patch["projects"][0]
    task = rt.context.task
    task.historic = trusted_history(mem, p)
    q = task.resolved_address[2] if getattr(task, "resolved_address", None) else s["question"]
    c = patch["context"]
    if (
        label(task) == "article"
        and task.intent_plan.article
        and patch["effective"] == task.intent_plan.article + "原文"
    ):
        return patch
    edited = bool(c.get("is_correction") or (label(task) == "uncertain" and EDIT.search(q)))
    multi = label(task) == "multi" or parallel(q)
    matrix = bool(
        GRID.search(q) or (task.historic or {}).get("grid") and (edited or STICK.search(q))
    )
    if matrix or (edited and len(q) > 15) or (multi and len(q) > 24):
        # Preserve the user's affirmative task even when the legacy modifier parser
        # would discard the text preceding the replacement operator.
        effective = patch["effective"].partition("，按顺序核对")[0]
        if edited or matrix or multi:
            if "《" not in q and not risky(q) and not getattr(mem, "label", None):
                effective = q
        if not effective or risky(effective):
            return patch
        c.update(
            focus=effective,
            subject="",
            article=c.get("article", "")
            if c.get("article") and c["article"] in article_ids(q)
            else "",
            articles=[a for a in c.get("articles", []) if a in article_ids(q)],
            anchors=[],
            carry={},
            question_facets=[],
            inherited_facets=False,
            is_correction=edited,
        )
        c["recall"].update(historyChars=0, reset=edited)
        patch.update(prev_ids=[], effective=effective, topics=[effective])
    else:
        patch = revise(amend(s, rt, patch), s, rt)
    if (
        label(task) in ("edit", "follow")
        and len(q) <= rt.context.store.budget.focus
        and not c.get("articles")
        and c.get("origin") == "follow"
        and not (task.historic or {}).get("substantive")
        and not mem.dirty
    ):
        predicate = prior_predicate(mem, p, rt.context.store.budget)
        if (
            predicate
            and not risky(predicate["question"])
            and len(predicate["question"]) <= rt.context.store.budget.focus
        ):
            task.historic = predicate
            c["based_on"] = predicate["turn"]
            task.log("恢复问项", f"跳过翻页和目录，恢复同一文件第 {predicate['turn']} 轮的提问")
    hist = previous(task, patch["effective"])
    if hist:
        c["recall"].update(
            historyChars=max(c["recall"]["historyChars"], len(hist)),
            budget=rt.context.store.budget.hint,
        )
        c["reference_turn"] = task.historic["turn"]
    return patch


def gather(s, rt):
    patch = gather_candidates(s, rt)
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
        c["evidence_format"] = getattr(task, "extraction_mode", "direct")
        if getattr(task, "gridstate", None):
            c["table_focus"] = task.gridstate
    return patch


def partition(s, rt):
    patch = split_question(s, rt)
    if patch.get("status") or patch.get("direct") or len(s.get("projects", [])) != 1:
        return patch
    c = dict(patch.get("context", s["context"]))
    axes = c.get("question_facets", []) or axes_for(s["effective"], [])
    c.update(question_facets=axes)
    patch["context"] = c
    return patch
