"Graph variant with separate file resolution, evidence filtering and bounded context."

import re

from engine.documents.articles import BOUND, article_ids, identify_names
from engine.documents.context import remember as resolve_multiple
from engine.graph.topics import HISTORY, LIST, SINGLE, SUBJ, clean_ref, slots_for
from engine.memory.records import terms
from engine.memory.slots import QUESTION, RESUME, REVISE, corrected, fields
from engine.retrieval.partition import partition as build_plan
from engine.routing.intent import label
from engine.routing.references import EDIT, Target, revised, scrub
from zhangheng.search import risky


def slot_group(axes, budget):
    if not axes or len(axes) > 8 or any(risky(x) for x in axes):
        return []
    return axes if len("；".join(axes)) <= budget.hint else []


def make_hint(c, text, budget):
    """Prior question fragments only. Never slice numbers or negative clauses."""
    if not budget.focus or re.search("重新|换成|改成|不问|不是|改用|这次只|另外|新问题", text):
        return ""
    s = c.get("focus", "")
    if s and len(s) <= budget.focus and "…" not in s:
        return s
    if not re.search("这|那|上|刚|继续|再|它|其中|同样|其余|呢|还|该", text):
        return ""
    parts = [t for t in c.get("question_facets", []) if "…" not in t and len(t) <= budget.focus]
    if len(parts) == 1:
        return parts[0]
    overlap = sorted([(len(terms(t) & terms(text)), t) for t in parts], reverse=True)
    if len(overlap) > 1 and overlap[0][0] > overlap[1][0] and overlap[0][0] >= 2:
        return overlap[0][1]
    return ""


def strip_directive(q):
    if len(q) < 12:
        return q
    pieces = re.split("[，,。；;？]", q, maxsplit=1)
    if len(pieces) > 1 and len(pieces[1]) >= 8 and len(pieces[0]) <= 32:
        if re.search(
            "第.{1,4}轮|那份|那本|那一份|那部|文件|材料|当时|刚才的|前面提到|回到|换回|说回|切回|查过的|讨论过",
            pieces[0],
        ) and not re.search(
            "第.{1,5}条|达到|超过|岁|人数|如果|不满|[级等档]|条件|除外|期限|金额|多少|是否|几[天时年]|谁",
            pieces[0],
        ):
            return scrub(pieces[1])
    return q


def remember(s, rt):
    store = rt.context.store
    task = rt.context.task
    m = store.journal.view
    if not m or m.sid != s["sid"]:
        raise ValueError("会话快照不可用")
    budget = store.budget
    HINT = budget.hint
    q = s["question"]
    if address := getattr(task, "resolved_address", None):
        project, frame, content = address
        choice = Target("number", project, frame, content)
        m.scope_decision = dict(
            mode="number", channel="address", anchored=True, candidates=0, fromPending=False
        )
        m.next_trail = {}
    else:
        choice = store.router.choose(q, m)

    def stop(msg, mode="clarify"):
        return dict(
            context=dict(turn=m.turn, project="", article="", origin=mode, based_on=0, anchors=[]),
            projects=[],
            status="clarify",
            intent="memory",
            answer=msg,
        )

    if choice.mode == "clear":
        return stop("已清空可继承的上下文。之前的对话仍可查阅，删除会话可移除本机记录。", "clear")
    if choice.mode == "stop":
        return stop(choice.reason)
    if choice.mode == "multi":
        return resolve_multiple(s, rt)
    p = choice.project
    prev = choice.prev
    m.selected = prev
    if prev and prev["project"] != p:
        raise ValueError("历史卡片与当前资料不一致")
    if p not in task.index.projects or risky(p):
        return stop("材料不可用，请核对标题。")
    text = choice.rest
    if choice.mode == "named":
        names, rest, unknown = identify_names(text, task.index)
        if len(names) > 1:
            return resolve_multiple(s, rt)
        if names == [p]:
            text = rest
    text = clean_ref(text, choice.mode)
    if choice.mode in ("number", "previous", "first", "alias", "topic", "nickname"):
        text = strip_directive(text)
    shift = bool(
        prev
        and re.fullmatch(
            r"(?!那(?:么|个|项)?呢|这个呢|还有呢|其他呢|费用呢|时间呢|期限呢|材料呢|条件呢|谁呢)[^，,。？！]{2,25}呢",
            scrub(text),
        )
        and not QUESTION.search(scrub(text)[:-1])
    )
    action = label(task)
    decision = task.intent_plan
    # Resolve scope on the original turn, then route the document-local operation.
    # Never expose a previous file, rejected article or unrelated condition to
    # the direct reader. Preserve the original question in the event store.
    if (
        action == "article"
        and decision.article
        and decision.margin >= 0.17
        and decision.article in q
        and len(article_ids(q)) <= 2
    ):
        text = decision.article + "原文"
        task.log("条号定位", "依据本轮最后确认的条号回查原文")
    edit = bool(
        (prev and action == "edit")
        or REVISE.search(q)
        or (action not in {"ask", "article", "multi", "follow"} and (EDIT.search(q) or shift))
    )
    replay = False
    if edit:
        text = corrected(revised(text))
    named = choice.mode in ("named", "explicit")
    back = choice.mode not in ("follow", "explicit", "named")
    text = re.sub("[，,]{2,}", "，", text)
    if not text or re.fullmatch(
        "呢|再查|重新查|重查|重答|再答一次|再看|同样的问题|原来的问题|再来一次", text
    ):
        if not prev:
            return stop("请补充想核查的条款或事项。")
        if "…" in prev["focus"] or len(prev["focus"]) > HINT:
            return stop("前问过长，无法完整恢复，请重新说明需要查询的条件。")
        text = prev["focus"]
        replay = True
    if re.fullmatch("(?:上|下)一条(?:的)?(?:原文|内容)?", text) and not prev:
        return stop("请先指定要查阅的条号。")
    arts = article_ids(text)
    link = prev and (back or BOUND.search(text) or re.search("原文|上一条|下一条|重查", text))
    if not arts and link and not edit and prev.get("article"):
        arts = [prev["article"]]
    keep = bool(prev and not edit and not named and (link or not arts))
    ask_again = bool(
        LIST.search(text)
        or (
            edit
            and not QUESTION.search(text)
            and len(text) < 26
            and (RESUME.search(q) or SUBJ.search(q))
        )
    )
    reuse = bool(prev and ask_again and not SINGLE.search(text))
    axes = (
        slot_group(
            slots_for(
                prev.get("question_facets", []),
                ("换成" + q if shift else q),
                prev.get("slots", {}).get("actor", []),
            ),
            budget,
        )
        if reuse
        else []
    )
    if len(axes) < 2:
        axes = []
    if replay:
        axes = []
    if reuse and prev.get("question_facets") and len(prev["question_facets"]) > 1 and not axes:
        return stop("无法安全沿用整组问项，请重新提供需要核查的项目。")
    if axes:
        text = text + "，按顺序核对" + "，".join(axes)
        task.log("沿用问点", f"第 {prev['turn']} 轮 · {len(axes)} 项 · 条件按本轮更新")
    hint = ""
    if axes:
        hint = "；".join(axes)
    elif not replay and keep and (len(text) < 32 or HISTORY.search(text)) and not arts:
        hint = make_hint(prev, text, budget)
    if not hint and keep and not arts and label(task) == "follow":
        focus = prev.get("focus", "")
        if "…" not in focus and len(focus) <= budget.focus:
            hint = focus
    if risky(hint):
        hint = ""
    anchor = prev["turn"] if prev and (not named or axes) else 0
    origin = (
        "return"
        if back
        else "switch"
        if named and m.head and m.head["project"] != p
        else "explicit"
        if named
        else "follow"
    )
    c = dict(
        project=p,
        turn=m.turn,
        origin=origin,
        based_on=anchor,
        article=arts[0] if len(arts) == 1 else "",
        articles=arts,
        subject="" if axes else hint,
        focus=choice.rest if axes else text,
        anchors=[],
        carry={},
        is_correction=edit,
        inherited_facets=bool(axes),
        question_facets=axes,
        recall=dict(
            route=choice.mode,
            recent=len(m.recent),
            read=m.reads,
            scanned=m.examined,
            historyChars=len(text) if replay else len(hint),
            budget=HINT if replay or axes else budget.focus,
            ref=anchor,
            reset=edit,
        ),
    )
    if edit:
        task.log("修订条件", "清除旧主体、原文锚点和数值，按当前条件重新检索")
    task.log(
        "会话定位", f"第 {m.turn} 轮 · {p} · 回指 {anchor or '无'} · 历史提示 {len(hint)}/{HINT} 字"
    )
    return dict(
        context=c,
        projects=[p],
        effective=text,
        topics=[text],
        intent="search",
        prev_ids=prev["anchors"] if keep and not arts else [],
    )


def partition(s, rt):
    patch = build_plan(s, rt)
    if patch.get("status") or patch.get("direct") or len(s.get("projects", [])) != 1:
        return patch
    c = dict(patch.get("context", s["context"]))
    axes = c.get("question_facets") or [
        x for x in fields(s["effective"], patch.get("plan", [])) if not risky(x)
    ]
    c.update(question_facets=axes)
    patch["context"] = c
    return patch
