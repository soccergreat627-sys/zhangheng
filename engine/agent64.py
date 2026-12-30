"""Per-session transactions, bounded recall and routing signals."""

import re
from time import perf_counter

from journal64 import Journal, check_sid
from live.logic import NUM, UNIT
from live.state import REVISE
from route64 import EDIT, Router, scrub
from src.rag.workflow import Context

from zhangheng.agent import Task
from zhangheng.store import check_text, new_id


class Store:
    def __init__(self, source, idx, path):
        self.source = source
        self.idx = idx
        self.journal = Journal(path, idx.revision)
        self.router = Router(idx.catalog)

    def index(self, *args):
        return self.idx

    def document(self, *args):
        return self.source.document(*args)

    def versions(self):
        return self.source.versions()

    def sessions(self):
        return self.journal.sessions()

    def history(self, sid, limit=100):
        m = self.journal.view
        if not m:
            return self.journal.page(sid, limit=limit)
        if m.sid != sid:
            raise ValueError("会话不符")
        cards = [m.selected] if getattr(m, "selected", None) else m.recent
        out = [dict(context=x, revision=self.idx.revision, projects=[x["project"]]) for x in cards]
        if m.turn > 1 and (not out or out[-1]["context"]["turn"] != m.turn - 1):
            out.append(
                dict(
                    context=dict(turn=m.turn - 1, origin="none"),
                    revision=self.idx.revision,
                    projects=[],
                )
            )
        return out[-limit:]

    def save(self, run):
        return self.journal.save(run)


LIST = re.compile(
    r"原顺序|照旧|前面那|那几项|那几个|那几条|那几列|[这那上前刚](?:面|才|次|个|里|的)*[一二三四五六七八两\d几]+(?:个|项|条|列|种)|其余不变|同样的?[问题项]|沿用|还[是按]那|不变|照上|同样|原来那|一样的"
)

SINGLE = re.compile("只[查看要问]|别的不用|其他不用|只剩|只想|仅[查看问]|其[他余]不问")

HISTORY = re.compile(
    "前面|之前|原来|上次|刚才|那份|本条|这条|同一|那个|此类|该|这种|上述|这类|换回|这项|回到|再看"
)

SUBJ = re.compile(
    "(?:换成|对象(?:改|换)?(?:成|为|是)?|主体(?:改|换)?(?:成|为|是)?|改[问用成为按]?|不是.+而是|按|实际是|换作)([^，,。？?；;、 ]{1,24})"
)


def slots_for(axes, question, actors=()):
    """Discard a changed subject or observed amount, keep the field predicate."""
    change = EDIT.search(question) or REVISE.search(question) or SUBJ.search(question)
    if not change:
        return axes
    obj = SUBJ.search(question)
    replacement = obj[1] if obj else ""
    blocked = list(actors) + re.findall(
        r"(?:并非|不是|别看|不要看|不问)([^，,。；;]{1,22}?)(?:而是|改为|，|换成|改成)", question
    )
    new = []
    for i, x in enumerate(axes):
        for a in blocked:
            if a and a not in replacement:
                x = x.replace(a, "")
        x = re.sub(NUM + UNIT, "", x)
        x = re.sub(r"(?:不满|未满|以上|以下|低于|高于|不超过|不足|多于|达到)(?=的|时|，|$)", "", x)
        if i == 0 or replacement:
            x = re.sub(r"^.{1,20}?(?:的|而言|情况下|的话|情形下|条件下)(?=.{2,})", "", x)
            k = re.search(
                r"一般|正常|最长|最短|能否|可否|需要|多久|多少|由谁|谁来|学几|有几|几[天个月年]|[能须]不|上限|下限|期限|费用|时限|金额|比例|补贴|标准|材料",
                x,
            )
            if k and 0 < k.start() <= 14 and replacement:
                x = x[k.start() :]
        new.append(scrub(x))
    return new if all(new) and len(set(new)) == len(new) else []


def clean_ref(q, mode):
    if mode in ("first", "number", "previous", "topic", "alias"):
        # Drop only a leading routing clause. Keep the question (including any fresh thresholds).
        q = re.sub(
            r"^(?:回到|还是|切回|再看|回看|说回|换回|以前|之前|转回|用|看)?(?:最早|最开始|一开始|最初|第一|上一|前一|另一|上上|刚才)(?:提到的|看的|问过的|的|问的|说的)?(?:那|这|一)?(?:份|部|篇|本|轮)(?:材料|公文|文件|法|文档|政策)?[，,的 ]*",
            "",
            q,
        )
        if mode in ("topic", "alias") and re.match(
            "^(?:说回|换回|切回|回到|之前|转回|回看|再看)", q
        ):
            m = re.match(r"^[^，,。？！]{1,35}[，,](.+)", q)
            if m and re.search(r"第.{1,8}条|原文|上一条|下一条", m[1]):
                q = m[1]
    return scrub(q)


class Agent:
    def ask(self, question="", session_id=None, template=None, project=None):
        sid = new_id() if session_id in ("", None) else session_id
        check_sid(sid)
        if template or project:
            raise ValueError("仅支持公文查阅")
        q = check_text(question, 600, not template)
        tick = perf_counter()
        with self._sessions[int(sid[-2:], 16) % len(self._sessions)]:
            task = Task(self.store.index(self.dense_path), self.model, tick)
            task.node_times = []
            state = dict(sid=sid, rid=new_id(), question=q, template=template, project=project)
            snap = self.store.journal.load(sid)
            with self.store.journal.using(snap):
                s = self.graph.invoke(state, context=Context(self.store, task, None))
            fallback = dict(
                origin="none",
                project="",
                article="",
                subject="",
                focus="",
                based_on=0,
                turn=snap.turn,
            )
            run = dict(
                id=s["rid"],
                session_id=sid,
                question=s["question"],
                status=s["status"],
                answer=s["answer"],
                projects=s.get("projects", []),
                topics=s.get("topics", []),
                intent=s["intent"],
                citations=task.citations,
                trace=task.trace,
                ranking=task.ranking,
                revision=task.index.revision,
                template=template,
                engine="langgraph",
                context=s.get("context", fallback),
                mode="llm" if task.calls else "local",
                tokens=task.tokens,
                nodes=s["nodes"],
                node_ms=task.node_times,
                model_calls=task.calls,
                fallbacks=task.failures,
                elapsed_ms=round((perf_counter() - tick) * 1000, 2),
            )
            run["context"]["turn"] = snap.turn
            self.store.save(run)
            return run
