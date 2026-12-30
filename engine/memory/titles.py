"File continuity and topic routing. Read only context from this validated revision."

import re

from engine.documents.articles import BOUND, TURN, article_ids, history_frames, identify_names
from engine.evidence import decisions
from engine.memory import references
from engine.memory import topics as topic_memory
from zhangheng.search import compact, grams

RETURN = re.compile(
    "回到|回去|说回|之前|上次|刚才那|前面|换回|再看|那份|那篇|那套|漏问|接着问|最初|最早|头一份|原来那|最开始|切回|跳回|刚刚那|还是那|上头|前面那|另外一份|开头"
)

ORD = re.compile(r"第([一二三四五六七八九十\d]+)(?:份|篇|个文件|部法|个材料)")

CHANGE = re.compile("改成|改为|换成|说错|改口|更正|不是.+是|不对|假如|如果|那要是|那如果|实际是")


def title_score(rest, projects):
    # Discount title grams shared by several visited documents.
    query = set(grams(compact(rest)))
    sets = {p: set(grams(references.signal(p))) for p in projects}
    return {
        p: len(query & (sets[p] - set().union(*(sets[k] for k in projects if k != p))))
        for p in projects
    }


def narrow(selected, rest, turn, prev):
    p = selected["project"]
    art = article_ids(rest)
    if not art and BOUND.search(rest) and selected.get("article"):
        art = [selected["article"]]
    prior = selected.get("focus", "")
    parent = selected.get("parent_topic", "")
    hint = parent[-43:] + "；" + prior if parent and len(references.signal(prior)) < 8 else prior
    c = dict(
        turn=turn,
        project=p,
        article=art[0] if len(art) == 1 else "",
        articles=art,
        based_on=selected["turn"],
        subject=hint[-108:],
        focus=rest,
        parent_topic=prior[-80:],
        anchors=[],
        origin="return" if selected != prev else "follow",
    )
    return dict(
        context=c,
        projects=[p],
        effective=rest,
        topics=[rest],
        intent="search",
        prev_ids=selected.get("anchors", []) if not art else [],
    )


def remember(s, rt):
    store = rt.context.store
    task = rt.context.task
    idx = task.index
    q = s["question"].strip()
    names, rest, unknown = identify_names(q, idx)
    history, turn = history_frames(store, s["sid"], idx.revision)
    unique = list(dict.fromkeys(h["project"] for h in history))
    # Explicit references outrank affinity. An ordinary follow-up stays in its file
    # unless the new wording supplies affirmative evidence of a different topic.
    if (
        names
        or unknown
        or not history
        or TURN.search(rest)
        or ORD.search(rest)
        or references.OTHER.search(rest)
        or references.FIRST.search(rest)
        or re.search("上上轮|上一条|下一条|前两轮|重答|重查|重新回答|再答", rest)
        or q.strip("。！! ") in topic_memory.CLEAN
        or not compact(rest)
    ):
        result = decisions.remember(s, rt)
        if names and result.get("projects") and "《" in q and CHANGE.search(q) and len(names) == 1:
            result["context"]["subject"] = ""
        return result
    prev = history[-1]
    selected = prev
    if len(unique) > 1:
        scores = title_score(rest, unique)
        votes = topic_memory.affinity(rest, history, idx)
        explicit = bool(RETURN.search(rest) or references.BACK.search(rest))
        if votes:
            top, body, prior, best = votes[0]
            here = next((x for x in votes if x[3]["project"] == prev["project"]), (0, 0, 0, prev))
            gap = top - (votes[1][0] if len(votes) > 1 else 0)
            title = sorted(scores, key=lambda x: -scores[x])
            if (
                scores[title[0]] >= 2
                and scores[title[0]] >= scores[title[1]] + 2
                and (explicit or scores[title[0]] >= 3)
            ):
                selected = next(h for h in reversed(history) if h["project"] == title[0])
            elif explicit:
                if gap < 0.36 and re.search("回到|说回|那份|那篇|回去|切回", rest):
                    return dict(
                        context=dict(turn=turn, origin="uncertain", project="", based_on=0),
                        status="clarify",
                        intent="memory",
                        answer="之前有几份相似的文件，请说一下文件名或指明第几轮。",
                    )
                if top > 0.9 and gap > 0.28:
                    selected = best
            elif not CHANGE.search(rest) and best["project"] != prev["project"]:
                # Do not silently switch on a generic question about the same subject.
                if gap >= 2.6 and (
                    (here[1] < 1 and body >= 4)
                    or (body >= 3.1 and prior >= 1.2 and here[1] < 1)
                    or (body >= 3 * here[1] + 1 and prior >= 2.5)
                ):
                    selected = best
    result = narrow(selected, rest, turn, prev)
    c = result["context"]
    task.log("会话定位", f"第 {turn} 轮 · {c['origin']} · {c['project']} {c['article']}")
    task.log("沿用线索", f"第 {c['based_on']} 轮 · 只沿用主题，使用当前文件重新取证")
    return result
