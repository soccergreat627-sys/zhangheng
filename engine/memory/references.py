"Resolve a thread using explicit references, provenance and lexical topic matches.\nMemory can direct a search. Only the current index can supply an answer."

import re
from collections import Counter, defaultdict
from difflib import SequenceMatcher

from engine.documents.articles import (
    ANAPHORA,
    ART,
    BOUND,
    CLEAN,
    TURN,
    article_ids,
    frame,
    history_frames,
    identify_names,
    names_for,
    number,
)
from zhangheng.search import compact, grams, risky

BACK = re.compile(
    "回到|回头|再回|回去|接着刚|接回|说回|再说|先前|之前|前面|刚才|刚刚|原来那|开始那|最初|最早|更早|上次|前头|还是.{0,9}那|再看.{0,9}那|最开头|起先|一开始|前边|最先|刚说|先说的|开头说|第一次提|谈过"
)

FIRST = re.compile("最初|最早|一开始|首轮|第一问|开头那|最开始|开头说|最先")

OTHER = re.compile(
    "上(?:一|个|一[份篇个部])(?:份|个|篇|部|材料|文件|办法|规定|通知|法|公文|政策|文档|制度)|前一份|上份|上一份"
)

REFER = re.compile(
    "那|它|这个|那里|这项|这类|这种|这些|前述|上述|同样|刚才|上面|前一个|前者|后者|同一|也要|如果|要是|换成|对应|该|接着|其中|的话|还是|呢|也一样|刚刚|反过来|另外|继续"
)

FILLER = re.compile(
    "关于|文件|政策|材料|通知|办法|规定|管理|回到|回去|之前|前面|上面|原先|前头|刚才|这里|那个|这份|那份|这篇|那篇|说的|提到|想问|一下|请问|问题|换成|再看|还是|接着|前边|可以|分别|多少|什么|哪些|怎么|哪个|几天|多久|有没有|需要|时间|还有|是不是|能不能|上一个|刚刚|起来|我们|你说|最早|最初|一开始|是否"
)


def signal(q):
    return compact(FILLER.sub("", BACK.sub("", TURN.sub("", ART.sub("", q)))))


def match_topic(q, hist, index):
    """A rare mention in the title or previous question is stronger than a hit in body text."""
    key = signal(q)[:160]
    tokens = set(grams(key))
    if not tokens or not hist:
        return []
    bag = defaultdict(set)
    cache = []
    for f in hist:
        project = f["project"]
        title = signal(project + index.names.get(project, ""))
        focus = signal(f.get("focus", ""))
        cites = " ".join(
            index.lookup[i]["text"][:220] for i in f.get("anchors", [])[:3] if i in index.lookup
        )
        body = signal(cites)
        bag[project].update(tokens.intersection(grams(title + focus + body)))
        cache.append((f, title, focus, body))
    df = Counter(g for s in bag.values() for g in s)
    groups = {}
    for f, title, focus, body in cache:

        def rate(text):
            if not text:
                return 0
            shared = tokens.intersection(grams(text))
            if not shared:
                return 0
            longest = SequenceMatcher(None, key, text, autojunk=False).find_longest_match().size
            return sum(1 / df[u] for u in shared) + max(0, longest - 2) * 0.6

        a, b, c = rate(title), rate(focus), rate(body)
        value = max(1.3 * a, b, 0.62 * c) + 0.16 * b + 0.07 * c
        old = groups.get(f["project"])
        if old is None or value >= old[0]:
            groups[f["project"]] = (value, f)
    return sorted(groups.values(), key=lambda v: (-v[0], -v[1]["turn"]))


def resolve(s, store, index):
    q = s["question"].strip()
    hist, n = history_frames(store, s["sid"], index.revision)
    blank = dict(
        turn=n,
        based_on=0,
        origin="clarify",
        project="",
        article="",
        articles=[],
        focus="",
        subject="",
        anchors=[],
    )

    def clarify(msg):
        return dict(context=blank, status="clarify", answer=msg, intent="memory")

    if q.strip("。！! ") in CLEAN:
        return frame(s, store, index)
    projects, rest, unknown = identify_names(q, index)
    if unknown or re.search("《[^》]+》", rest) or any(risky(p) for p in projects):
        return clarify("文件名称有歧义或未收录，请从目录选择。")
    last = hist[-1] if hist else None
    selected = last
    m = TURN.search(rest)
    returning = False
    if m:
        returning = True
        selected = next((h for h in hist if h["turn"] == number(m[1])), None)
        if selected and projects and selected["project"] not in projects:
            return clarify("指定轮次和文件不一致，请确认要查看哪份材料。")
    elif not projects and re.search("上上轮|上上个问题|前两轮", rest):
        selected = hist[-2] if len(hist) > 1 else None
        returning = True
    elif not projects and OTHER.search(rest):
        selected = next((h for h in reversed(hist) if h["project"] != last["project"]), None)
        returning = True
    elif not projects and FIRST.search(rest):
        selected = hist[0] if hist else None
        returning = True
    elif projects:
        selected = next((h for h in reversed(hist) if h["project"] in projects), None)
        returning = bool(selected and last and last["project"] != selected["project"])
    elif BACK.search(rest) or re.search("那份|那篇|那个文件|那部|那套|换回|再聊|再问问", rest):
        ranked = match_topic(rest, hist, index)
        if ranked:
            best, which = ranked[0]
            gap = best - (ranked[1][0] if len(ranked) > 1 else 0)
            if best >= 0.98 and gap >= 0.28:
                selected = which
                returning = bool(which != last)
            elif len(ranked) > 1 and re.search(
                "回到|说回|再回|换回|回头|那份|那篇|那部|那套", rest
            ):
                return clarify("之前涉及多份材料，请指出文件名或希望回到第几轮。")
    if returning and not selected:
        return clarify("找不到该轮可用的上下文，请重新指定材料。")
    named = bool(projects)
    if not projects and selected:
        projects = [selected["project"]]
    if not projects or len(projects) > 3:
        return clarify("请先指定一至三份文件，或从目录选择。")
    p = projects[0] if len(projects) == 1 else ""
    same = bool(selected and selected["project"] == p)
    retry = bool(
        re.fullmatch(
            r"(?:请|帮我)?(?:再答|重答|重查|重新回答|再问|再查|重问)(?:一下|一次)?(?:第\s*.{1,5}(?:问|轮|个问题))?[？?。]?",
            rest,
        )
    )
    repeat = bool(
        re.fullmatch(
            "呢|也一样|同样的问题|也查一下|那呢|换成|一样呢|再看|一样吗|也一样吗", compact(rest)
        )
    )
    if retry or repeat or not compact(rest):
        previous = selected if retry else last
        if not previous or not previous.get("focus"):
            return clarify("请说明具体要查的事项。")
        rest = previous["focus"]
    art = article_ids(rest)
    need_art = bool(BOUND.search(rest) or retry or (m and not named) or FIRST.search(rest))
    inherited = selected.get("article", "") if same and not art and need_art else ""
    if inherited:
        art = [inherited]
    if same and need_art and not art and len(selected.get("articles", [])) > 1:
        return clarify("上次指向多个条文，请指定条号。")
    if same and not art and selected["article"] and re.search("上一条|下一条", rest):
        z = ART.search(selected["article"])
        if z and not z[2]:
            art = [f"第{number(z[1]) + (1 if '下一条' in rest else -1)}条"]
    dependent = not named or bool(REFER.search(rest) or m)
    useful = (
        same
        and dependent
        and (REFER.search(rest) or returning or len(signal(rest)) <= 9 or ANAPHORA.search(rest))
    )
    if art and not inherited and not m:
        useful = False
    prior = selected.get("focus", "") if useful else ""
    # Do not recursively concatenate the whole chat. Keep at most one earlier topic as a hint.
    if prior and len(signal(prior)) < 6 and selected.get("parent_topic"):
        prior = selected["parent_topic"][:52] + "；" + prior
    origin = (
        "return"
        if returning
        else "switch"
        if named and last and not same
        else "explicit"
        if named
        else "follow"
    )
    ctx = dict(
        blank,
        origin=origin,
        project=p,
        focus=rest,
        subject=prior[-128:],
        article=art[0] if len(art) == 1 else "",
        articles=art,
        based_on=selected["turn"] if same and (dependent or returning) else 0,
        parent_topic=selected["focus"][:100] if same and useful else "",
    )
    if len(projects) > 1:
        occurrences = []
        for name, owners in names_for(index).items():
            if len(owners) == 1 and (owner := next(iter(owners))) in projects and name in q:
                occurrences.append((q.index(name), -len(name), owner))
        spans = []
        covered = set()
        for i, neg, pname in sorted(occurrences):
            if pname in covered or (spans and i < spans[-1][1]):
                continue
            spans.append((i, i - neg, pname))
            covered.add(pname)
        paired = {
            pname: q[end : spans[j + 1][0] if j + 1 < len(spans) else len(q)].strip(
                "《》 及与和，；?？：、"
            )
            for j, (_, end, pname) in enumerate(spans)
        }
        if all(len(compact(v)) >= 3 for v in paired.values()):
            ctx["paired"] = paired
    return dict(
        context=ctx,
        projects=projects,
        effective=rest,
        topics=[rest],
        intent="search",
        prev_ids=selected["anchors"] if same and useful and (not art or inherited) else [],
    )


def remember(s, rt):
    task = rt.context.task
    result = resolve(s, rt.context.store, task.index)
    c = result["context"]
    task.log("会话定位", f"第 {c['turn']} 轮 · {c['origin']} · {c['project']} {c['article']}")
    if c["based_on"]:
        task.log("沿用线索", f"第 {c['based_on']} 轮，仅用于重新定位和检索。")
    return result
