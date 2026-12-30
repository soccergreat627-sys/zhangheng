"""Configurable projections of the conversation log with reset barriers."""

import contextvars
import re
import sqlite3
import time
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from engine.memory.records import (
    CANDIDATES,
    SCHEMA,
    check_sid,
    compact,
    load_record,
    normal,
    pack,
    short,
    terms,
    unpack,
)
from engine.routing.aliases import check_label
from engine.routing.continuity import ranked_topic


@dataclass(frozen=True)
class Budget:
    recent: int = 4
    files: int = 8
    block: int = 8
    hint: int = 224
    focus: int = 62
    pending: int = 3

    def __post_init__(self):
        if not (
            1 <= self.recent <= 128
            and 1 <= self.files <= 128
            and 0 <= self.block <= 128
            and 0 <= self.hint <= 512
            and 0 <= self.focus <= 512
            and 0 <= self.pending <= 32
        ):
            raise ValueError("超出记忆预算")


DEFAULT = Budget()


class View:
    def __init__(self, j, sid):
        self.j = j
        self.sid = check_sid(sid)
        with j.db() as db:
            db.execute("BEGIN")
            st = j.state(db, sid)
            self.floor = st["floor"]
            self.turn = st["n"] + 1
            self.dirty = st["dirty"]
            key = (j.rev, sid, self.floor)
            self.key = key
            self.recent = [
                load_record(r[0])
                for r in db.execute(
                    "SELECT frame FROM events WHERE rev=? AND sid=? AND epoch=? AND frame IS NOT NULL ORDER BY n DESC LIMIT ?",
                    (*key, j.budget.recent),
                )
            ][::-1]
            rows = db.execute(
                "SELECT project,n,first FROM docs WHERE rev=? AND sid=? AND epoch=? ORDER BY n DESC",
                key,
            )
            self.positions = {r[0]: (r[1], r[2]) for r in rows}
            self.cards = {c["turn"]: c for c in self.recent}
            for n, first in list(self.positions.values())[: j.budget.files]:
                if n not in self.cards:
                    self.cards[n] = j.frame(db, sid, n, self.floor)
            self.head = self.recent[-1] if self.recent else None
            self.reads = len(self.cards)
            self.examined = 0

            self.aliases = {
                t[0]: t[1]
                for t in db.execute(
                    "SELECT alias,project FROM labels WHERE rev=? AND sid=? AND epoch=?", key
                )
            }
            self.trail = {}
            self.last_scope = ""
            if self.dirty and self.turn > self.floor + 1:
                row = db.execute(
                    "SELECT body FROM events WHERE rev=? AND sid=? AND epoch=? AND n=?",
                    (*key, self.turn - 1),
                ).fetchone()
                if row:
                    prev = unpack(row[0])
                    if prev["status"] == "clarify":
                        trail = prev["context"].get("pending_scope", {})
                        if trail.get("age", 0) <= j.budget.pending:
                            self.trail = trail
                    elif (
                        prev["status"] in ("invalid", "abstained")
                        and len(prev.get("projects", [])) == 1
                    ):
                        self.last_scope = prev["projects"][0]
            self.topic = partial(ranked_topic, self)

    def get(self, n):
        if not self.floor < n < self.turn:
            return None
        if n not in self.cards:
            with self.j.db() as db:
                self.cards[n] = self.j.frame(db, self.sid, n, self.floor)
            self.reads += 1
        return self.cards[n]

    def latest(self, p):
        if p in self.positions:
            return self.get(self.positions[p][0])


class Ledger:
    """Single transactional writer for sessions, labels, summaries and evidence links."""

    def __init__(self, path, revision, budget=DEFAULT):
        self.budget = budget
        self._snapshot = contextvars.ContextVar("last_read", default=None)
        self.path = Path(path)
        self.path.parent.mkdir(exist_ok=True, parents=True)
        self.rev = str(revision)
        import hashlib

        self.prefix = "v" + hashlib.sha256(self.rev.encode()).hexdigest()
        self._view = contextvars.ContextVar("projection", default=None)
        with self.db() as con:
            con.execute("pragma journal_mode=WAL")
            con.executescript(SCHEMA)
        with self.db(True) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS labels(rev TEXT,sid TEXT,epoch INTEGER,alias TEXT,title TEXT,project TEXT,PRIMARY KEY(rev,sid,epoch,alias))"
            )
            db.execute(
                "CREATE TRIGGER IF NOT EXISTS drop_labels AFTER DELETE ON chats BEGIN DELETE FROM labels WHERE sid=OLD.sid AND rev=OLD.rev; END"
            )

    @contextmanager
    def db(self, write=False):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN") if write else None
            yield db
            if db.in_transaction:
                db.commit()
        finally:
            db.close()

    def _bind(self, db, sid, epoch, p, label):
        key = check_label(label)
        args = (self.rev, sid, epoch, key)
        old = db.execute(
            "SELECT project FROM labels WHERE rev=? AND sid=? AND epoch=? AND alias=?", args
        ).fetchone()
        if old and old[0] != p:
            raise ValueError("简称已被占用")
        db.execute("INSERT OR IGNORE INTO labels VALUES(?,?,?,?,?,?)", (*args, label, p))

    def change(self, sid, p, label, remove=False):
        with self.db(True) as db:
            floor = self.state(db, sid)["floor"]
            args = (self.rev, sid, floor)
            if remove:
                db.execute(
                    "DELETE FROM labels WHERE rev=? AND sid=? AND epoch=? AND alias=? AND project=?",
                    (*args, check_label(label), p),
                )
                return
            if not db.execute(
                "SELECT 1 FROM docs WHERE rev=? AND sid=? AND epoch=? AND project=?", (*args, p)
            ).fetchone():
                raise ValueError("请先查阅这份文件")
            self._bind(db, sid, floor, p, label)

    def state(self, db, sid):
        row = db.execute(
            "SELECT * FROM chats WHERE rev=? AND sid=?", (self.rev, check_sid(sid))
        ).fetchone()
        return dict(row) if row else dict(n=0, floor=0, dirty=0, name="")

    def sessions(self):
        with self.db() as db:
            return [
                dict(id=r["sid"], title=r["name"], turns=r["n"])
                for r in db.execute(
                    "SELECT * FROM chats WHERE rev=? ORDER BY touched DESC", (self.rev,)
                )
            ]

    def rename(self, sid, title):
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 60:
            raise ValueError("会话标题限 1 到 60 字")
        with self.db(True) as db:
            if not db.execute(
                "UPDATE chats SET name=? WHERE rev=? AND sid=?",
                (title.strip(), self.rev, check_sid(sid)),
            ).rowcount:
                raise ValueError("会话不存在")

    def delete(self, sid):
        args = (self.rev, check_sid(sid))
        with self.db(True) as db:
            if not self.state(db, sid)["n"]:
                raise ValueError("会话不存在")
            db.execute(
                "DELETE FROM recall WHERE rowid IN (SELECT id FROM events WHERE rev=? AND sid=?)",
                args,
            )
            for table in ("events", "episodes", "docs", "chats"):
                db.execute("DELETE FROM " + table + " WHERE rev=? AND sid=?", args)
            db.execute("INSERT OR IGNORE INTO retired VALUES(?,?)", args)

    def page(self, sid, before=0, limit=32):
        with self.db() as db:
            rows = db.execute(
                "SELECT body FROM events WHERE rev=? AND sid=? AND n<? ORDER BY n DESC LIMIT ?",
                (self.rev, check_sid(sid), before or 2**62, max(1, min(limit, 100))),
            )
            return [unpack(r[0]) for r in rows][::-1]

    def frame(self, db, sid, n, floor):
        if not floor < n < 2**62:
            return None
        row = db.execute(
            "SELECT frame FROM events WHERE rev=? AND sid=? AND n=? AND epoch=?",
            (self.rev, sid, n, floor),
        ).fetchone()
        return load_record(row[0]) if row and row[0] else None

    def scope(self, sid, floor):
        return self.prefix + "s" + sid + "e" + str(floor)

    @contextmanager
    def using(self, snap):
        t = self._view.set(snap)
        try:
            yield
        finally:
            self._view.reset(t)

    @property
    def view(self):
        return self._view.get()

    def _describe(self, sid, query="", before=0):
        if not isinstance(query, str) or len(query) > 120:
            raise ValueError("搜索词过长")
        with self.db() as db:
            db.execute("BEGIN")
            st = self.state(db, sid)
            key = (self.rev, sid, st["floor"])
            stats = db.execute(
                "SELECT coalesce(sum(raw),0),coalesce(sum(length(body)),0) FROM events WHERE rev=? AND sid=?",
                key[:2],
            ).fetchone()
            heads = [
                self.frame(db, sid, r[0], st["floor"])
                for r in db.execute(
                    "SELECT n FROM docs WHERE rev=? AND sid=? AND epoch=? ORDER BY n DESC LIMIT 32",
                    key,
                )
            ]
            pages = [
                load_record(r[0])
                for r in db.execute(
                    "SELECT summary FROM episodes WHERE rev=? AND sid=? AND epoch=? ORDER BY ending DESC LIMIT 20",
                    key,
                )
            ]
            matched = [
                dict(
                    turn=x["n"],
                    question=x["question"],
                    project=x["project"],
                    eligible=bool(x["project"] and x["n"] > st["floor"]),
                )
                for x in db.execute(
                    "SELECT n,question,project FROM events WHERE rev=? AND sid=? AND n<? AND (instr(question,?) OR instr(project,?)) ORDER BY n DESC LIMIT 40",
                    (*key[:2], before or 2**62, query, query),
                )
            ]
            return dict(
                turns=st["n"],
                floor=st["floor"],
                blocked=bool(st["dirty"]),
                files=heads,
                blocks=pages,
                items=matched,
                raw=stats[0],
                compressed=stats[1],
                limits=dict(
                    recent=self.budget.recent,
                    files=self.budget.files,
                    block=self.budget.block,
                    candidates=CANDIDATES,
                    hint=self.budget.hint,
                ),
            )

    def inspect(self, sid, *args):
        result = self._describe(sid, *args)
        with self.db() as db:
            result["aliases"] = [
                dict(name=r[0], project=r[1])
                for r in db.execute(
                    "SELECT title,project FROM labels WHERE rev=? AND sid=? AND epoch=? ORDER BY alias",
                    (self.rev, sid, result["floor"]),
                )
            ]
        result["limits"].update(vars(self.budget))
        current = self.load(sid)
        result["pending_scope"] = dict(
            count=len(current.trail.get("ids", [])), age=current.trail.get("age", 0)
        )
        return result

    def load(self, sid):
        m = View(self, sid)
        self._snapshot.set(m)
        m.previous_decision = {}
        if m.turn <= m.floor + 1:
            return m
        with self.db() as db:
            row = db.execute(
                "SELECT body FROM events WHERE rev=? AND sid=? AND epoch=? AND n=?",
                (*m.key, m.turn - 1),
            ).fetchone()
        if not row:
            return m
        prev = unpack(row[0])
        trace = prev["context"].get("scope_decision") or {}
        m.previous_decision = trace
        if m.last_scope and not trace.get("anchored"):
            m.last_scope = ""
        if m.trail and m.trail.get("age", 1) > self.budget.pending:
            m.trail = {}
        return m

    def save(self, run):
        snap = self._snapshot.get()
        if snap and snap.sid == run["session_id"] and snap.turn == run["context"]["turn"]:
            run["context"]["pending_scope"] = getattr(snap, "next_trail", {})
            run["context"]["scope_decision"] = getattr(snap, "scope_decision", {})
        else:
            snap = None
        BLOCK = self.budget.block
        sid = check_sid(run["session_id"])
        if str(run["revision"]) != self.rev:
            raise ValueError("索引版本已变更")
        c = run["context"]
        q = run["question"]
        with self.db(True) as db:
            st = self.state(db, sid)
            n = st["n"] + 1
            floor = st["floor"]
            if db.execute(
                "SELECT 1 FROM retired WHERE rev=? AND sid=?", (self.rev, sid)
            ).fetchone():
                raise ValueError("已删除的会话不能再次写入")
            if c["turn"] != n:
                raise ValueError("会话已更新，请刷新再提问")
            clear = c.get("origin") == "clear"
            ok = bool(
                run["status"] == "answered"
                and c.get("project")
                and run["projects"] == [c["project"]]
                and not clear
            )
            good = (
                ok
                and bool(run.get("citations"))
                and all(x["project"] == c["project"] for x in run["citations"])
            )
            if ok and not good:
                raise ValueError("引用不在当前文件内")
            if clear:
                floor = n
            frame = compact(c) if good else None
            if frame:
                frame["focus"] = short(
                    c.get("focus"), max(220, self.budget.hint, self.budget.focus)
                )
            registered = False
            if snap and getattr(snap, "label", None) and not clear:
                parent, label = snap.label
                local = (
                    run["status"] == "clarify"
                    and not run["projects"]
                    and getattr(snap, "label_only", False)
                )
                # A user supplied exact full title is independent of the answer.
                identified = (
                    parent == c.get("project")
                    and run["projects"] == [parent]
                    and (
                        any(normal(x) == normal(parent) for x in re.findall("《([^》]+)》", q))
                        or (c.get("scope_decision") or {}).get("declared")
                        == [normal(label), parent]
                    )
                )
                if local or identified or (good and parent == c["project"]):
                    self._bind(db, sid, floor, parent, label)
                    if local:
                        registered = True
            project = frame["project"] if frame else ""
            dirty = (
                0
                if good or clear or registered
                else (
                    1 if run["status"] != "answered" or len(run["projects"]) != 1 else st["dirty"]
                )
            )
            raw = pack(run).encode()
            db.execute(
                "INSERT INTO chats VALUES(?,?,?,?,?,?,?) ON CONFLICT(rev,sid) DO UPDATE SET n=excluded.n,floor=excluded.floor,dirty=excluded.dirty,touched=excluded.touched",
                (self.rev, sid, q[:55], n, floor, dirty, time.time_ns()),
            )
            rid = db.execute(
                "INSERT INTO events(rev,sid,n,epoch,project,frame,question,raw,body) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    self.rev,
                    sid,
                    n,
                    floor,
                    project,
                    pack(frame) if frame else None,
                    q,
                    len(raw),
                    zlib.compress(raw, 4),
                ),
            ).lastrowid
            key = (self.rev, sid, floor)
            if frame:
                db.execute(
                    "INSERT INTO docs VALUES(?,?,?,?,?,?) ON CONFLICT(rev,sid,epoch,project) DO UPDATE SET n=excluded.n",
                    (*key, project, n, n),
                )
                grams = " ".join(
                    sorted(terms(frame["focus"] + " " + " ".join(frame.get("question_facets", []))))
                )
                db.execute(
                    "INSERT INTO recall(rowid,scope,grams) VALUES(?,?,?)",
                    (rid, self.scope(sid, floor), grams),
                )
            if BLOCK and n > floor and (n - floor) % BLOCK == 0:
                # Extractive episode index. Only commits with checked evidence contribute.
                cards = [
                    load_record(x[0])
                    for x in db.execute(
                        "SELECT frame FROM events WHERE rev=? AND sid=? AND epoch=? AND n>? AND frame IS NOT NULL ORDER BY n",
                        (*key, n - BLOCK),
                    )
                ]
                last = {x["project"]: x for x in cards}
                summary = dict(
                    start=n - BLOCK + 1,
                    end=n,
                    files=len(last),
                    accepted=len(cards),
                    items=[
                        dict(project=p, turn=x["turn"], topic=short(x["focus"], 44))
                        for p, x in sorted(last.items(), key=lambda y: -y[1]["turn"])[:4]
                    ],
                )
                db.execute("INSERT INTO episodes VALUES(?,?,?,?,?)", (*key, n, pack(summary)))
