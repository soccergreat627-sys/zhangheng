"""Bind the workspace to its immutable corpus and serialize turns per session."""

import threading
from time import perf_counter

from engine.graph.opening import TitleIndex
from engine.graph.state import Context
from engine.graph.workflow import compile_workflow
from engine.memory.journal import DEFAULT, Ledger
from engine.memory.records import check_sid
from engine.models.settings import DENSE
from engine.routing.intent import IntentModel
from engine.routing.router import DocumentRouter
from engine.tables.columns import Grid
from engine.workbench.library import DocumentLibrary
from zhangheng.agent import Task
from zhangheng.store import check_text, new_id


class Store:
    """Revision-bound adapters used by graph nodes, the library and the session journal."""

    def __init__(self, source, idx, path, budget=DEFAULT):
        self.source = source
        self.idx = idx
        self.budget = budget
        self.journal = Ledger(path, idx.revision, budget)
        self.router = DocumentRouter(idx.catalog, idx, budget)
        self.tables = Grid(idx)
        self.library = DocumentLibrary(idx)
        self.title_index = TitleIndex(idx.catalog)
        self.intents = IntentModel(idx.dense, idx.catalog)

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


class Agent:
    """One compiled workflow with per-session serialization."""

    def __init__(self, store, model, dense_path=DENSE):
        self.store, self.model, self.dense_path = store, model, dense_path
        self._sessions = [threading.Lock() for _ in range(64)]
        self.graph = compile_workflow()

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
