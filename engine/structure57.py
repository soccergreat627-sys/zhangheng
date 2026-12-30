"Article/section navigation and explicit per-conversation reference resolution."

import re
import unicodedata
from collections import defaultdict

from zhangheng.search import compact, risky

NUM = r"[0-9０-９一二三四五六七八九十百千万零〇两]+"

ART = re.compile(r"第\s*(" + NUM + r")\s*条(?:之(" + NUM + "))?")

START_ART = re.compile(r"^\s*(?:[【\[])?" + ART.pattern)

CHAPTER = re.compile(r"^第" + NUM + r"[编章节]")

TURN = re.compile(r"第\s*(" + NUM + r")\s*(?:个问题|次提问|轮|问|次问|条问题)")

ANAPHORA = re.compile(
    r"^(?:那|还|再|它|其|该|上述|前述|对此|这|同一|如果|那么|若|换成|上面|前面|刚才)|其中|该(?:项|款|种|情形)|[呢吗]$"
)

BOUND = re.compile(r"本条|该条|这一条|这条|同条|同一条|该款|上面这条|此条|刚才那条|这款|原条文")

CLEAN = {"清除上下文", "清空上下文", "重置上下文", "清除记忆", "忘掉上文"}


def number(t):
    s = unicodedata.normalize("NFKC", t).replace("两", "二").replace("〇", "零")
    if s.isdecimal():
        return int(s)
    digits = "零一二三四五六七八九"
    result = n = 0
    for c in s:
        if c in digits:
            n = n * 10 + digits.index(c)
        else:
            result += (n or 1) * {"十": 10, "百": 100, "千": 1000, "万": 10000}[c]
            n = 0
    return result + n


def tag(m):
    return "第" + str(number(m[1])) + "条" + ("之" + str(number(m[2])) if m[2] else "")


def article_ids(q):
    return list(dict.fromkeys(tag(m) for m in ART.finditer(q)))


class Outline:
    def __init__(self, index):
        self.by_id = {}
        self.articles = defaultdict(list)
        self.peers = {}
        self.groups = defaultdict(list)
        last = chapter = address = None
        for d in index.docs:
            source = (d["project"], d["source"], d["version"])
            if source != last:
                chapter = address = ""
                last = source
            text = d["text"].strip()
            if CHAPTER.match(text) and len(text) < 96:
                chapter = text
                address = ""
            m = START_ART.match(text)
            if m:
                address = tag(m)
            elif d.get("kind") == "article":
                h = ART.search(d["title"])
                if h:
                    address = tag(h)
            self.by_id[d["id"]] = (chapter, address)
            if address:
                self.articles[d["project"], address].append(d)
            self.peers[d["id"]] = (source, len(self.groups[source]))
            self.groups[source].append(d)

    def neighbor(self, d, offset):
        group, p = self.peers[d["id"]]
        if not 0 <= p + offset < len(self.groups[group]):
            return None
        x = self.groups[group][p + offset]
        return (
            x
            if self.by_id[x["id"]] == self.by_id[d["id"]] and abs(x["id"] - d["id"]) == abs(offset)
            else None
        )


def names_for(index):
    out = defaultdict(set)
    for p in index.projects:
        out[p].add(p)
        if p.startswith("中华人民共和国") and len(p) > 9:
            out[p[7:]].add(p)
        title = getattr(index, "names", {}).get(p, "")
        if len(title) > 5:
            out[title].add(p)
    return out


def identify_names(q, index):
    aliases = names_for(index)
    hits = []
    rest = q
    for name in sorted(aliases, key=len, reverse=True):
        if name not in rest:
            continue
        if len(aliases[name]) != 1:
            return [], q, True
        key = next(iter(aliases[name]))
        hits.append((q.index(name), key))
        rest = rest.replace(name, " " * len(name))
    projects = list(dict.fromkeys(p for _, p in sorted(hits)))
    unknown = bool(re.search(r"《[^》\s][^》]*》", rest))
    if unknown and not projects:
        return [], rest, True
    return projects, re.sub(r"《\s*》", "", rest).strip(" ，。?:：？、"), False


def history_frames(store, sid, revision):
    # Never read whole answer text into the prompt. Restrict even replay to this revision.
    rows = store.history(sid, 100)
    frames = []
    for r in rows:
        c = r.get("context", {})
        if r["revision"] != revision or c.get("origin") in ("clear", "clarify"):
            frames = []
        elif len(r.get("projects", [])) > 1:
            frames = []
        elif c.get("project") and c.get("origin") != "none":
            frames.append(c)
    return frames, (rows[-1].get("context", {}).get("turn", len(rows)) + 1 if rows else 1)


def frame(state, store, index):
    q = state["question"].strip()
    hist, turn = history_frames(store, state["sid"], index.revision)
    default = dict(
        origin="none",
        turn=turn,
        based_on=0,
        project="",
        article="",
        focus="",
        subject="",
        anchors=[],
    )

    def stop(msg, origin="clarify"):
        return dict(
            context={**default, "origin": origin}, status="clarify", answer=msg, intent="memory"
        )

    if q.strip("。！! ") in CLEAN:
        return stop("已清除当前会话的检索上下文。旧记录仍可查看，请重新指定文件。", "clear")
    projects, rest, unknown = identify_names(q, index)
    if unknown:
        return stop("文件名无法唯一匹配，请从公开库选择。")
    if any(risky(p) for p in projects):
        return stop("请重新选择公开文件。")
    last = hist[-1] if hist else None
    prev = last
    m = TURN.search(rest)
    back = bool(m or re.search("最初|最早|一开始|开头那|首轮|第一问", rest))
    if m:
        prev = next((c for c in hist if c["turn"] == number(m[1])), None)
    elif back:
        prev = hist[0] if hist else None
    elif re.search("上上轮|上上个问题|前两轮", rest):
        prev = hist[-2] if len(hist) > 1 else None
        back = True
    elif re.search(r"上(?:一|个)(?:份|部|篇)(?:材料|文件|法|公文)", rest) and last and not projects:
        prev = next((c for c in reversed(hist) if c["project"] != last["project"]), None)
        back = True
    if back and not prev:
        return stop("当前版本或清除后的会话中找不到该轮，请重新指明材料。")
    named = bool(projects)
    if not projects and prev:
        projects = [prev["project"]]
    if not projects or len(projects) > 3 or not set(projects) <= set(index.projects):
        return stop("请先指定一至三份文件，或从目录插入文件名。")
    project = projects[0] if len(projects) == 1 else ""
    same = prev is not None and prev["project"] == project
    origin = (
        "return"
        if back and same
        else "switch"
        if named and last and not same
        else "explicit"
        if named
        else "follow"
    )
    replay = bool(
        re.fullmatch(
            r"(?:请|帮我)?(?:再答|重答|重查|重新回答|再问|再查)(?:一下|一次)?(?:第\s*"
            + NUM
            + r"\s*(?:问|轮|个问题))?",
            rest,
        )
    )
    if (
        not compact(rest)
        or replay
        or re.fullmatch("呢|也一样|同样的问题|也查一下|那呢|换成|一样呢|再看", rest)
    ):
        if not prev or not prev["focus"]:
            return stop("请说明具体要查的事项。")
        rest = prev["focus"]
    arts = article_ids(rest)
    anaphora = bool(ANAPHORA.search(rest) or BOUND.search(rest) or back or replay)
    hint = prev["focus"] if same and anaphora else ""
    explicit_ref = back or BOUND.search(rest) or replay
    inherited = prev["article"] if same and prev["article"] and not arts and explicit_ref else ""
    if not arts and explicit_ref and not inherited and same and len(prev.get("articles", [])) > 1:
        return stop("此前涉及多个条文，请指定要看的条号。")
    if inherited:
        arts = [inherited]
    if not arts and same and prev["article"] and re.search(r"上一条|下一条", rest):
        match = ART.search(prev["article"])
        if match and not match[2]:
            arts = [f"第{number(match[1]) + (1 if '下一条' in rest else -1)}条"]
    if arts and not inherited and not back:
        hint = ""
    if not arts and not same and BOUND.search(rest) and not named:
        return stop("请明确要查的条号。")
    c = dict(
        default,
        origin=origin,
        based_on=prev["turn"] if same and (not named or hint or back) else 0,
        project=project,
        article=arts[0] if len(arts) == 1 else "",
        articles=arts,
        subject=hint[:140],
        focus=rest,
        anchors=[],
    )
    return dict(
        projects=projects,
        effective=rest,
        topics=[rest],
        intent="search",
        context=c,
        prev_ids=prev.get("anchors", []) if same and not named and (not arts or inherited) else [],
    )
