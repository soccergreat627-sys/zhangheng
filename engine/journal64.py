"Local event log, file checkpoints and a bounded, queryable projection of a conversation."

import contextvars
import json
import re
import sqlite3
import time
import unicodedata
import zlib
from contextlib import contextmanager
from pathlib import Path

RECENT, FILES, BLOCK, CANDIDATES, HINT = 8, 8, 12, 24, 160


def pack(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def normal(s):
    return re.sub("[^a-z0-9一-鿿]", "", unicodedata.normalize("NFKC", s).lower())


def terms(text):
    grams = set()
    for word in re.findall(r"[a-z0-9一-鿿]+", unicodedata.normalize("NFKC", text).lower()):
        for n in (2, 3):
            grams.update(word[i : i + n] for i in range(len(word) - n + 1))
    return grams


def check_sid(s):
    if not isinstance(s, str) or not re.fullmatch("[a-f0-9]{32}", s):
        raise ValueError("无效的会话编号")
    return s


def short(s, n):
    s = str(s or "")
    return s if len(s) <= n else s[: n // 2] + "…" + s[-(n - n // 2 - 1) :]


def compact(c):
    # Never archive a model answer or a generated value as a recall hint.
    keys = (
        "project",
        "turn",
        "article",
        "articles",
        "origin",
        "based_on",
        "anchors",
        "axes64",
        "slots",
        "edit62",
        "inherited62",
    )
    out = {k: c[k] for k in keys if k in c}
    out.update(
        focus=short(c.get("focus"), 220),
        anchors=c.get("anchors", [])[:8],
        article=c.get("article", ""),
    )
    return out


SCHEMA = """
CREATE TABLE IF NOT EXISTS chats(
 rev TEXT NOT NULL, sid TEXT NOT NULL, name TEXT, n INTEGER DEFAULT 0, floor INTEGER DEFAULT 0,
 dirty INTEGER DEFAULT 0, touched INTEGER, PRIMARY KEY(rev,sid));
CREATE TABLE IF NOT EXISTS events(
 id INTEGER PRIMARY KEY AUTOINCREMENT,rev TEXT,sid TEXT,n INTEGER,epoch INTEGER,project TEXT,
 frame TEXT,question TEXT,raw INTEGER,body BLOB, UNIQUE(rev,sid,n));
CREATE INDEX IF NOT EXISTS bydoc ON events(rev,sid,epoch,project,n DESC);
CREATE TABLE IF NOT EXISTS docs(rev TEXT,sid TEXT,epoch INTEGER,project TEXT,n INTEGER,first INTEGER,PRIMARY KEY(rev,sid,epoch,project));
CREATE INDEX IF NOT EXISTS recentfile ON docs(rev,sid,epoch,n DESC);
CREATE TABLE IF NOT EXISTS episodes(rev TEXT,sid TEXT,epoch INTEGER,ending INTEGER,summary TEXT,PRIMARY KEY(rev,sid,epoch,ending));
CREATE VIRTUAL TABLE IF NOT EXISTS recall USING fts5(scope,grams, tokenize='unicode61');
CREATE TABLE IF NOT EXISTS retired(rev TEXT,sid TEXT,PRIMARY KEY(rev,sid));
"""


def unpack(blob):
    return json.loads(zlib.decompress(blob))


class Journal:
    def __init__(self, path, revision):
        self.path = Path(path)
        self.path.parent.mkdir(exist_ok=True, parents=True)
        self.rev = str(revision)
        import hashlib

        self.prefix = "v" + hashlib.sha256(self.rev.encode()).hexdigest()
        self._view = contextvars.ContextVar("projection", default=None)
        with self.db() as con:
            con.execute("pragma journal_mode=WAL")
            con.executescript(SCHEMA)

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
        return json.loads(row[0]) if row and row[0] else None

    def scope(self, sid, floor):
        return self.prefix + "s" + sid + "e" + str(floor)

    def save(self, run):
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
            project = frame["project"] if frame else ""
            dirty = (
                0
                if good or clear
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
            if n > floor and (n - floor) % BLOCK == 0:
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

    def inspect(self, sid, query="", before=0):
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
                json.loads(r[0])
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
                    recent=RECENT, files=FILES, block=BLOCK, candidates=CANDIDATES, hint=HINT
                ),
            )

    def load(self, sid):
        return Snapshot(self, sid)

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


class Snapshot:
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
                    (*key, RECENT),
                )
            ][::-1]
            rows = db.execute(
                "SELECT project,n,first FROM docs WHERE rev=? AND sid=? AND epoch=? ORDER BY n DESC",
                key,
            )
            self.positions = {r[0]: (r[1], r[2]) for r in rows}
            self.cards = {c["turn"]: c for c in self.recent}
            for n, first in list(self.positions.values())[:FILES]:
                if n not in self.cards:
                    self.cards[n] = j.frame(db, sid, n, self.floor)
            self.head = self.recent[-1] if self.recent else None
            self.reads = len(self.cards)
            self.examined = 0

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

    def topic(self, text):
        gram = terms(text)
        if not gram:
            return
        expr = (
            "scope:"
            + self.j.scope(self.sid, self.floor)
            + " AND grams:("
            + " OR ".join('"' + g + '"' for g in sorted(gram, key=lambda x: (-len(x), x))[:50])
            + ")"
        )
        with self.j.db() as db:
            matches = db.execute(
                "SELECT events.frame FROM recall JOIN events ON events.id=recall.rowid WHERE recall MATCH ? AND rev=? AND sid=? AND epoch=? AND n<? ORDER BY rank LIMIT ?",
                (expr, *self.key, self.turn, CANDIDATES),
            ).fetchall()
        self.examined = len(matches)
        scored = []
        for row in matches:
            c = json.loads(row[0])
            score = sum(len(k) - 1 for k in gram & terms(c["focus"]))
            if score >= 2:
                scored.append((score, c["turn"], c))
        if not scored:
            return
        scored.sort(reverse=True)
        top = scored[0]
        if any(x[2]["project"] != top[2]["project"] and x[0] >= top[0] * 0.8 for x in scored[1:]):
            return
        return top[2]
