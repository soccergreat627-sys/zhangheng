"Open a file as a first-class local intent, distinct from an evidence query.\n\nOnly catalog identity or a choice of a specific catalog entry can open a file.\nAn opening carries the file identity, never the overview excerpt as a retrieval hint."

import re
import threading
from collections import defaultdict
from time import perf_counter
from unicodedata import normalize

import agent681 as prior
import evidence682
from agent61 import Work
from journal64 import normal
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from memory65 import DEFAULT
from route64 import number
from settings_zh import DENSE
from src.rag.workflow import Context
from structure57 import NUM, START_ART
from tools682 import Library682 as Library
from tools682 import article_gaps

from zhangheng.search import risky

_EXT = re.compile(r"\.(?:docx?|pdf|rtf|wps|txt|odt)$", re.I)

_OPEN = re.compile(
    r"^(?:麻烦|请你|请|能否|帮我|给我|我想|我要|先|再|想|能不能|可以)*"
    r"(?:打开|调出|选中|选择|查阅|阅读|查看|翻开|浏览|看看|看下|切换到|切到|回到|改看|换到|换成|换回|切回|查找|找一下|查一下|看一下|文件名|文档名|查|看)"
    r"(?:一下|下)?(?:文件|文档|公文|资料)?[:：]?"
)

_OVERVIEW = re.compile(
    r"[,。]?(?:请|帮我|给我|我想|先|再|想|的|看|下|一下|显示|展示|打开|查看|介绍|梳理|给出|列出|"
    r"这份|这一份|这个|这篇|它|该|当前|本|文件|文档|公文|内容|全文|主要|章节|结构|条款|和|与|、|及|,){0,10}"
    r"(?:概览和目录|概览|概要|目录|简介|主要内容|摘要|大纲|概况|主要讲了什么|讲了什么|主要内容是什么|主要讲什么)(?:吧|呢|吗)?$"
)

_TAIL = re.compile(r"(?:这份文件|这个文件|这份文档|吧|好吗|可以吗|呢)$")

_COMMAND = re.compile(r"打开文件编号[：:](.+)")

_PUNCT = " \t\n\r,，。!！?？;；:："

_HEADING = re.compile(
    r"^\s*第\s*[一二三四五六七八九十百千万零〇两0-9０-９]+\s*(?:章|篇|编|部分|节)"
)

_DOC_END = re.compile(
    r"(?:规定|办法|条例|细则|规章|规范|实施方案|章程|指南|通告|通知|意见|规划|报告|指引|预案|公报)(?:\([^()]{1,20}\))?$"
)

_SCOPE = re.compile(
    r"适用于|适用范围|适用对象|主要任务|总体目标|主要目标|旨在|制定本(?:办法|规定|条例|细则|规划|方案)"
)

_FULL_QUESTION = re.compile(
    r"有[哪些何无]|几[条章]|第.{1,8}[条章]|能否|是否|怎么|如何|多少|哪些|什么|谁|[，,；;]|[?？]"
)

_CHOICE = re.compile(
    r"(?:就|选|选择|打开|用|是|我要|选中)?第?([1-8一二三四五六七八两])(?:个|份|本|部|篇)(?:文件|文档|公文)?(?:吧|的)?$"
)

_POINTER = re.compile(
    r"(?:(上上|上|前)一?(?:份|本|部|篇|个)|第("
    + NUM
    + r")(份|本|部|篇|轮))(?:的)?(?:文件|文档|公文)?$"
)

_NEGATED = re.compile(
    r"^(?:请|先|暂时)?(?:不要|别|不再|不想|不用|不)(?:打开|选择|选中|调出|查看|看|查|切换到|切到)"
)

_BARE_ARTICLE = re.compile(r"(" + NUM + r"条(?:之" + NUM + r")?)(?:的?(?:原文|内容))?$")

_NEXT_ARTICLE = re.compile(
    r"(?:请|帮我|再|继续|看|查|翻到|读){1,4}([上下]一条)(?:的?(?:原文|内容))?$"
)


def _compact(text):
    return "".join(normalize("NFKC", text).casefold().split()).strip(_PUNCT)


def _key(text):
    text = _EXT.sub("", _compact(text))
    if len(text) > 1 and (text[0], text[-1]) in [
        ("《", "》"),
        ("“", "”"),
        ("「", "」"),
        ('"', '"'),
        ("'", "'"),
    ]:
        text = text[1:-1]
    return _EXT.sub("", text)


def _active(m):
    if not m.dirty:
        return (m.head or {}).get("project")
    if m.last_scope:
        return m.last_scope
    # A request for "next" before choosing an article should not invalidate
    # the selected file. Restore its identity only, never a failed answer.
    trace = m.previous_decision
    if trace.get("anchored") and not m.trail and trace.get("retained682") in m.positions:
        return trace["retained682"]


class Suggestions(list):
    """Substring matches are proposals, even when only one file was found."""


class Titles:
    """Keep collisions visible, including collisions after Unicode normalization."""

    def __init__(self, catalog):
        self.exact = defaultdict(set)
        self.records = {}
        self.commands = {}
        for item in catalog:
            p = item["project"]
            title = item.get("title") or p
            for name in (p, title):
                folded = _key(name)
                if folded:
                    self.exact[folded].add(p)
            self.records[p] = dict(
                key=p, title=title, code=str(item.get("id") or ""), group=item.get("group") or ""
            )
        for p, d in self.records.items():
            # An explicit local identifier is unambiguous even if two files
            # share their visible title, issuer or import code.
            command = "打开文件编号：" + (d["code"] or str(len(self.commands) + 1))
            while _compact(command) in self.commands:
                command += "-" + str(len(self.commands) + 1)
            self.commands[_compact(command)] = p
            d["command"] = command

    def find(self, question, m):
        """Return None for a normal question, [] for an absent file, or candidate keys."""
        q = _compact(question)
        if not q or risky(q):
            return None
        if _COMMAND.fullmatch(q):
            return [self.commands[q]] if q in self.commands else []
        choice = _CHOICE.fullmatch(q)
        offered = m.trail.get("offered682", ())
        if choice and offered:
            i = number(choice[1])
            return [offered[i - 1]] if i <= len(offered) else []
        if q in self.exact:
            return sorted(self.exact[q])
        # Match an entire title before stripping commands, so an actual title
        # beginning with 查 or ending in 目录 is not reinterpreted.
        opener = _OPEN.match(q)
        rest = q[opener.end() :] if opener else q
        for value in (q, rest):
            key = _key(value)
            if key in self.exact:
                return sorted(self.exact[key])
        if _OVERVIEW.fullmatch(q):
            active = _active(m)
            return [active] if active else []
        if opener and normal(rest) in m.aliases:
            return [m.aliases[normal(rest)]]
        pointer = _POINTER.fullmatch(rest)
        if pointer and not m.trail:
            if pointer[1]:
                i = 2 if pointer[1] == "上上" else 1
                names = list(m.positions)
            else:
                n = number(pointer[2])
                if pointer[3] == "轮":
                    hit = m.get(n)
                    return [hit["project"]] if hit else []
                i = n - 1
                names = sorted(m.positions, key=lambda p: m.positions[p][1])
            return [names[i]] if 0 <= i < len(names) else []
        # Suffixes are removed only if the remaining text is a literal title.
        for value in (q, rest):
            for suffix in (_OVERVIEW, _TAIL):
                match = suffix.search(value)
                if match:
                    # 文件、章节等词也可能是正式标题的一部分，保留最长完整标题。
                    for end in range(len(value) - 1, match.start() - 1, -1):
                        name = _key(value[:end])
                        if name in self.exact and suffix.fullmatch(value[end:]):
                            return sorted(self.exact[name])
        # An unresolved title, especially an unknown edition, must not bind
        # to a similar active file. Never turn a question into a partial match.
        key = _key(rest)
        wrapped = rest.startswith("《") and rest.endswith("》") and rest.count("《") == 1
        filename = bool(_EXT.search(rest.rstrip('"”》')))
        direct = bool(opener and re.search(r"打开|切换到|选中|调出|翻开|浏览", opener[0]))
        looks_like_title = len(key) >= 5 and _DOC_END.search(key)
        if not (wrapped or filename or direct or looks_like_title):
            return None
        if not (wrapped or filename) and (
            _FULL_QUESTION.search(rest) or "《" in rest or "》" in rest
        ):
            return None
        if not (wrapped or filename or direct) and (
            re.search(
                "上[一轮]|之前|前面|刚才|哪个|有何|相关|有什么|回到|不要|不是|别看|不看|不查|不问|这份|别的|根据|按|沿用|另[一个份]|什么",
                rest,
            )
            or (m.head and not opener and len(key) < 8)
        ):
            return None
        if len(key) >= 3:
            return Suggestions(
                sorted({p for name, values in self.exact.items() if key in name for p in values})
            )
        return []


def _excerpt(rows, title):
    # Prefer an explicit statement of scope or purpose over a cover heading,
    # issuer, print date, approval notice, or the first cell of a table.
    def score(row):
        body = row["text"].strip()
        if _key(body) == _key(title) or not body:
            return 0
        if row["cell"] and not START_ART.match(body) and len(body) < 18:
            return 1
        if row["kind"] in ("heading", "section") or re.search(
            r"现予印发|特此通知|^抄送|\.{3,}|…{2,}", body
        ):
            return 1
        if "适用于" in body and len(body) >= 12:
            return 6
        if _SCOPE.search(body) and len(body) > 14:
            return 5
        if len(body) >= 18 and re.search("[。；;，,]", body):
            return 4
        if len(body) > 8:
            return 3
        return 2

    return max(rows, key=score)


def _overview(lib, key):
    page = lib.read(key, limit=48)
    doc, rows, outline = page["doc"], page["rows"], page["outline"]
    if not rows or doc["key"] != key:
        raise ValueError("当前资料库没有可读的正文。")
    excerpt = _excerpt(rows, doc["title"])
    text = excerpt["text"]
    if len(text) > 220:
        # Display a prefix, keeping the complete indexed citation for verification.
        text = text[:220] + "…"
    articles = [x for x in outline if START_ART.match(x["title"])]
    sections = [x for x in outline if _HEADING.match(x["title"])]
    if len(sections) >= 2 and articles:
        listing, kind = sections, "sections"
    elif outline:
        listing, kind = outline, "outline"
    else:
        # Never imply that an unstructured document has official chapter headings.
        listing = [
            dict(id=r["id"], title=r["text"][:48] + ("…" if len(r["text"]) > 48 else ""), level=1)
            for r in rows
            if r["text"].strip() and not r["cell"]
        ][:8]
        kind = "preview"
        if not listing:
            # Real spreadsheets need row labels, not invented article numbers.
            seen = set()
            kind = "rows"
            for r in rows:
                if r["cell"] and r["text"].strip():
                    t, n = r["cell"][:2]
                    if (t, n) not in seen:
                        seen.add((t, n))
                        listing.append(
                            dict(id=r["id"], title=f"表{t} 第{n}行 · {r['text'][:40]}", level=1)
                        )
                    if len(listing) >= 8:
                        break
    return dict(
        doc=doc,
        excerpt=dict(id=excerpt["id"], text=text),
        sections=len(sections),
        articles=len(articles),
        gaps=article_gaps(articles),
        outline=listing[:40],
        total=len(listing),
        outlineType=kind,
    )


def _answer(card):
    return (
        f"已选定《{card['doc']['title']}》，可以直接追问。\n原文摘录　{card['excerpt']['text']} [1]"
    )


class Store(prior.Store):
    def __init__(self, source, idx, path, budget=DEFAULT):
        super().__init__(source, idx, path, budget)
        self.library682 = Library(idx)
        self.titles682 = Titles(idx.catalog)


def _select(store, m, task, keys):
    valid = [p for p in keys if p in task.index.projects and not risky(p)]
    task.log("本地文件定位", f"匹配 {len(valid)} 份文件")
    chosen = len(valid) == 1 and not isinstance(keys, Suggestions)
    m.scope_decision = dict(
        mode="named" if chosen else "stop",
        channel="catalog",
        anchored=chosen,
        fromPending=bool(m.trail),
        candidates=len(valid),
    )
    c = dict(turn=m.turn, project="", origin="clarify", based_on=0, anchors=[], article="")
    if not chosen:
        if not valid:
            message = "没有找到对应的文件。请核对文件名，或在文件库里搜索关键词。"
        else:
            message = (
                "找到一份标题相近的文件，请确认是否打开。"
                if len(valid) == 1
                else f"找到 {len(valid)} 份文件，请确认要打开哪一份。"
            )
            if len(valid) > 8:
                message += "下方显示前 8 份，可补充地区、年份或完整标题。"
            c["choices682"] = [dict(store.titles682.records[p]) for p in valid[:8]]
            if store.budget.pending:
                m.next_trail = dict(
                    ids=valid[:80], age=1, atoms=[], support=0, offered682=valid[:8]
                )
        return dict(context=c, projects=[], status="clarify", intent="memory", answer=message)
    key = valid[0]
    overview = _overview(store.library682, key)
    task.cite(task.index.lookup[overview["excerpt"]["id"]])
    task.log("提取概览", f"{overview['doc']['count']} 个片段，按原文坐标生成目录")
    c.update(
        project=key,
        origin="overview",
        overview682=overview,
        articles=[],
        axes64=[],
        focus="",
        subject="",
        carry={},
        inherited62=False,
        edit62=False,
    )
    return dict(
        context=c,
        projects=[key],
        topics=[],
        effective="",
        status="answered",
        intent="overview",
        answer=_answer(overview),
    )


def intake(s, rt):
    patch = prior.base.intake(s, rt)
    if patch.get("intent") == "chat":
        m = rt.context.store.journal.view
        key = _active(m)
        patch["answer"] = (
            f"当前文件是《{key}》。可以直接问具体事项，或输入条号查原文。"
            if key
            else "你好，输入文件名就能打开概览和目录，也可以直接提问。"
        )
        if key:
            m.scope_decision = dict(
                mode="follow",
                channel="greeting",
                anchored=True,
                retained682=key,
                fromPending=False,
                candidates=0,
            )
    return patch


def _query(s, titles):
    """Preserve the original message in the journal. Normalize navigation only."""
    q = _compact(s["question"])
    article = _BARE_ARTICLE.fullmatch(q)
    if article:
        return dict(s, question="第" + article[1] + "原文")
    adjacent = _NEXT_ARTICLE.fullmatch(q)
    if adjacent:
        return dict(s, question=adjacent[1] + "原文")
    original = s["question"].strip()
    opener = _OPEN.match(original)
    if opener:
        rest = original[opener.end() :].lstrip()
        title = re.match(r"^《([^《》]+)》(?:\.(?:docx?|pdf|txt|wps))?", rest, re.I)
        if title:
            ids = titles.exact.get(_key(title[1]), ())
            tail = rest[title.end() :].lstrip(_PUNCT)
            if len(ids) == 1 and tail and "《" not in tail:
                return dict(s, question="《" + next(iter(ids)) + "》" + tail)
    return s


def remember(s, rt):
    store, task = rt.context.store, rt.context.task
    m = store.journal.view
    if not m or m.sid != s["sid"]:
        raise ValueError("会话快照不可用")
    keys = store.titles682.find(s["question"], m)
    if keys is not None:
        return _select(store, m, task, keys)
    q = _compact(s["question"])
    excluded = _NEGATED.match(q)
    if excluded and q[excluded.end() :] and _key(q[excluded.end() :]) in store.titles682.exact:
        return dict(
            context=dict(
                turn=m.turn, project="", origin="clarify", based_on=0, anchors=[], article=""
            ),
            projects=[],
            status="clarify",
            intent="memory",
            answer="未打开该文件。请说明想查看哪份文件。",
        )
    if m.dirty and not m.last_scope:
        m.last_scope = _active(m) or ""
    patch = prior.remember(_query(s, store.titles682), rt)
    if patch.get("status"):
        return patch
    # A document opener has no previous user predicate. Its title is a file
    # pointer; it must not be replayed as a question, a condition or an article.
    previous = getattr(task, "historic", None)
    if previous:
        card = m.get(previous["turn"])
        if card and card.get("origin") == "overview":
            task.historic = None
            patch["context"].pop("ref67", None)
            patch["context"]["recall64"]["historyChars"] = 0
            if not patch.get("effective"):
                return _select(store, m, task, [card["project"]])
    return patch


def publish(s, rt):
    return evidence682.check(s, rt.context.task) or prior.publish(s, rt)


def verify(s, rt):
    if s.get("intent") != "overview":
        m = rt.context.store.journal.view
        trace = getattr(m, "scope_decision", {})
        if (
            s.get("status") == "clarify"
            and trace.get("mode") == "follow"
            and trace.get("anchored")
            and _active(m)
            and s.get("projects") == [_active(m)]
        ):
            trace["retained682"] = _active(m)
        return prior.base.verify(s, rt)
    task = rt.context.task
    (key,) = s["projects"]
    c = s["context"]
    # Bind every heading and the excerpt to this exact mounted file. The
    # journal's single-document/citation invariant is unchanged.
    canonical = _overview(rt.context.store.library682, key)
    source = task.index.lookup[canonical["excerpt"]["id"]]
    if (
        source["project"] != key
        or c["project"] != key
        or c["overview682"] != canonical
        or task.citations != [dict(source, n=1)]
        or s["answer"] != _answer(canonical)
    ):
        raise ValueError("概览与当前文件不一致")
    task.log("核对引用", "概览和目录已回查当前版本，下一轮仅继承文件范围")
    return {}


def graph():
    # Same evidence pipeline as V6.8.1. The new local intent uses the
    # remember -> verify -> commit edge and the existing transaction.
    g = StateGraph(Work, context_schema=Context)

    def wrap(fn):
        def run(state: Work, runtime: Runtime[Context]):
            start = perf_counter()
            result = fn(state, runtime)
            result["nodes"] = state.get("nodes", []) + [fn.__name__]
            runtime.context.task.node_times.append(round((perf_counter() - start) * 1000, 3))
            return result

        return run

    for fn in (
        intake,
        remember,
        prior.partition,
        prior.gather,
        prior.expand,
        prior.attribute,
        prior.validate,
        prior.reconcile,
        publish,
        verify,
        prior.commit,
    ):
        g.add_node(fn.__name__, wrap(fn))
    g.add_edge(START, "intake")
    g.add_conditional_edges(
        "intake", lambda s: "verify" if s.get("status") else "remember", ["verify", "remember"]
    )
    for a, b in [("remember", "partition"), ("partition", "gather")]:
        g.add_conditional_edges(a, lambda s, n=b: "verify" if s.get("status") else n, ["verify", b])
    g.add_conditional_edges(
        "gather",
        lambda s: "verify" if s.get("status") else "publish" if s["direct"] else "expand",
        ["verify", "publish", "expand"],
    )
    g.add_conditional_edges(
        "validate",
        lambda s: "reconcile" if s.get("pending") else "publish",
        ["reconcile", "publish"],
    )
    for a, b in [
        ("expand", "attribute"),
        ("attribute", "validate"),
        ("reconcile", "publish"),
        ("publish", "verify"),
        ("commit", END),
    ]:
        g.add_edge(a, b)
    g.add_edge("verify", "commit")
    return g.compile()


class Agent(prior.Agent64):
    def __init__(self, store, model, dense_path=DENSE):
        self.store, self.model, self.dense_path = store, model, dense_path
        self._sessions = [threading.Lock() for _ in range(64)]
        self.graph = graph()
