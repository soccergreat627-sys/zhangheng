"Document routing among visited files, without making an earlier article an implicit hard filter."

import re
from collections import Counter

from engine.documents.articles import (
    BOUND,
    CLEAN,
    TURN,
    article_ids,
    history_frames,
    identify_names,
    number,
)
from engine.memory.references import BACK, FIRST, OTHER, match_topic, resolve, signal
from zhangheng.search import compact, grams


def affinity(q, history, index):
    # Distinctive bigrams in the title, user turns and local evidence votes.
    seen = list(dict.fromkeys(h["project"] for h in history))
    key = signal(q)
    words = set(grams(key))
    if not words:
        return []
    prior = {h["project"]: (z, h) for z, h in match_topic(q, history, index)}
    df = Counter()
    for w in words:
        df[w] = len(
            {
                index.docs[i]["project"]
                for i, n in index.posts.get(w, ())
                if index.docs[i]["project"] in seen
            }
        )
    output = []
    for p in seen:
        score, frame = prior.get(p, (0, None))
        if not frame:
            continue
        ranked = index.bm25(key, p)[:5]
        coverage = set()
        best = 0
        for j in ranked:
            ss = set(grams(index.features[j][1])) & words
            coverage.update(ss)
            best = max(best, sum(1 / max(1, df[x]) for x in ss))
        unique = sum(1 for x in coverage if df[x] == 1)
        body = best + 0.48 * unique
        output.append((min(score, 6) * 0.76 + body, body, score, frame))
    return sorted(output, key=lambda x: -x[0])


def route(s, st, index):
    q = s["question"].strip()
    prior, n = history_frames(st, s["sid"], index.revision)
    p, rest, unknown = identify_names(q, index)
    result = resolve(s, st, index)
    if p or unknown or not prior or q.strip("。！! ") in CLEAN:
        return result
    prev = prior[-1]
    selected = prev
    m = TURN.search(rest)
    names = list(dict.fromkeys(x["project"] for x in prior))
    number_ref = re.search(r"第([一二三四五六七八九十\d]+)(?:份|篇|个文件|部法|个材料)", rest)
    if m:
        selected = next((f for f in prior if f["turn"] == number(m[1])), None)
        if not selected:
            return result
    elif number_ref:
        k = number(number_ref[1])
        if not 1 <= k <= len(names):
            return dict(
                context=dict(turn=n, origin="clarify", project="", based_on=0),
                status="clarify",
                answer="没有找到该顺序的材料，请提供文件名称。",
                intent="memory",
            )
        selected = next(f for f in reversed(prior) if f["project"] == names[k - 1])
    elif FIRST.search(rest):
        selected = prior[0]
    elif OTHER.search(rest) or re.search("上上轮|前两轮|上一条|下一条|重答|重查|重新回答", rest):
        return result
    elif len(names) > 1 and len(signal(rest)) >= 2:
        votes = affinity(rest, prior, index)
        if votes:
            total, body, topic, best = votes[0]
            second = votes[1][0] if len(votes) > 1 else 0
            deliberate = bool(
                BACK.search(rest)
                or re.search(
                    "回|再看|接上|那[份部篇]|再问|刚才|先聊|接着|换|那边|再说|上次|还有.*那", rest
                )
            )
            if best["project"] == prev["project"]:
                selected = best if deliberate and topic >= 1 else prev
            elif (deliberate and total - second >= 0.38 and (topic >= 0.8 or body >= 1.4)) or (
                total - second >= 1.9 and body >= 2.1 and (topic >= 0.9 or body >= 3.7)
            ):
                selected = best
            elif result.get("status"):
                return result
            elif result["context"].get("origin") == "return":
                selected = next(
                    (f for f in prior if f["turn"] == result["context"]["based_on"]), prev
                )
    if result.get("status") and selected == prev:
        return result
    if not compact(rest):
        return result
    chosen = selected["project"]
    art = article_ids(rest)
    inherit = bool(BOUND.search(rest)) and not art
    if inherit and selected["article"]:
        art = [selected["article"]]
    if inherit and not art and len(selected.get("articles", [])) > 1:
        return result
    focus = selected["focus"]
    context = focus[-96:]
    if len(signal(focus)) <= 7 and selected.get("parent_topic"):
        context = selected["parent_topic"][:48] + "；" + context
    state = dict(
        turn=n,
        project=chosen,
        article=art[0] if len(art) == 1 else "",
        articles=art,
        based_on=selected["turn"],
        subject=context,
        focus=rest,
        parent_topic=focus[:80],
        anchors=[],
        origin="return" if selected != prev or m else "follow",
    )
    return dict(
        context=state,
        projects=[chosen],
        effective=rest,
        topics=[rest],
        intent="search",
        prev_ids=selected["anchors"],
    )


def remember(s, rt):
    task = rt.context.task
    result = route(s, rt.context.store, task.index)
    c = result["context"]
    task.log(
        "会话定位",
        f"第 {c['turn']} 轮 · {c['origin']} · {c.get('project', '')} {c.get('article', '')}",
    )
    if c.get("based_on"):
        task.log("沿用线索", f"回查第 {c['based_on']} 轮提到的文件，按当前问法重新检索。")
    return result
