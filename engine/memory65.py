"""Configurable projections of the conversation log with reset barriers."""

import json
import time
import zlib
from dataclasses import dataclass
from functools import partial

from journal64 import Snapshot, check_sid, compact, pack, short, terms, unpack
from reference641 import AliasJournal
from studio642 import ranked_topic


@dataclass(frozen=True)
class Budget:
    recent: int = 8
    files: int = 8
    block: int = 12
    hint: int = 160
    focus: int = 62
    pending: int = 6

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


DEFAULT = Budget(recent=4, files=8, block=8, hint=224, focus=62, pending=3)


class Ledger(AliasJournal):
    def __init__(self, path, revision, budget=DEFAULT):
        self.budget = budget
        super().__init__(path, revision)

    def load(self, sid):
        s = View(self, sid)
        self._snapshot.set(s)
        return s

    def inspect(self, sid, *args):
        result = super().inspect(sid, *args)
        result["limits"].update(vars(self.budget))
        current = self.load(sid)
        result["pending65"] = dict(
            count=len(current.trail.get("ids", [])), age=current.trail.get("age", 0)
        )
        return result

    def save(self, run):
        snap = self._snapshot.get()
        if snap and snap.sid == run["session_id"] and snap.turn == run["context"]["turn"]:
            run["context"]["pending65"] = getattr(snap, "next_trail", {})
            run["context"]["file65"] = getattr(snap, "scope_decision", {})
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
                if local or (good and parent == c["project"]):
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
                    sorted(terms(frame["focus"] + " " + " ".join(frame.get("axes64", []))))
                )
                db.execute(
                    "INSERT INTO recall(rowid,scope,grams) VALUES(?,?,?)",
                    (rid, self.scope(sid, floor), grams),
                )
            if BLOCK and n > floor and (n - floor) % BLOCK == 0:
                # Extractive episode index. Only commits with checked evidence contribute.
                cards = [
                    json.loads(x[0])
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


class View(Snapshot):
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
                json.loads(r[0])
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
                        trail = prev["context"].get("pending65", {})
                        if trail.get("age", 0) <= j.budget.pending:
                            self.trail = trail
                    elif (
                        prev["status"] in ("invalid", "abstained")
                        and len(prev.get("projects", [])) == 1
                    ):
                        self.last_scope = prev["projects"][0]
            self.topic = partial(ranked_topic, self)
