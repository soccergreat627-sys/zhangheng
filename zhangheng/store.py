"Local document revisions and immutable index snapshots."

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from zhangheng.ingest import parse

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs(
 name TEXT NOT NULL, version INTEGER NOT NULL, project TEXT NOT NULL,
 digest TEXT NOT NULL, active INTEGER NOT NULL, count INTEGER NOT NULL,
 PRIMARY KEY(name,version));
CREATE UNIQUE INDEX IF NOT EXISTS current ON docs(name) WHERE active=1;
CREATE TABLE IF NOT EXISTS chunks(
 id INTEGER PRIMARY KEY, name TEXT, version INTEGER, title TEXT, text TEXT,
 locator TEXT, kind TEXT, FOREIGN KEY(name,version) REFERENCES docs);
CREATE INDEX IF NOT EXISTS by_document ON chunks(name,version);
CREATE TABLE IF NOT EXISTS audit(
 seq INTEGER PRIMARY KEY, event TEXT, target TEXT, detail TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
"""


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def check_text(value, length, required=True):
    if (
        not isinstance(value, str)
        or len(value) > length
        or (required and not value.strip())
        or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", value)
    ):
        raise ValueError(f"请检查输入类型、空值和长度（最多 {length} 字）")
    return value.strip()


def new_id():
    return uuid4().hex


class Store:
    def __init__(self, path, seed=False):
        self.path = Path(path)
        self.path.parent.mkdir(exist_ok=True, parents=True)
        self._lock = threading.RLock()
        self._cache = {}
        with self.tx() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def tx(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute("PRAGMA foreign_keys = ON")
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def ingest(self, name, data, project="", active=True, only_new=False):
        name = check_text(name, 200)
        if re.search(r"[/\\:\r\n]", name) or name in {".", ".."}:
            raise ValueError("请提供不带路径的文件名")
        project = check_text(project, 40, False) or "未分组"
        if any(c in project for c in "\n\r"):
            raise ValueError("项目名不能换行")
        parts = parse(name, data)
        sha = hashlib.sha256(data).hexdigest()
        with self.tx(True) as db:
            last = db.execute(
                "SELECT * FROM docs WHERE name=? ORDER BY version DESC LIMIT 1", (name,)
            ).fetchone()
            if last and last["project"] != project:
                raise ValueError("同名文件已属于其他项目，请重命名后再导入")
            if last and (
                only_new
                or (
                    last["digest"] == sha
                    and last["project"] == project
                    and last["active"] == active
                )
            ):
                return dict(last)
            version = last["version"] + 1 if last else 1
            db.execute("UPDATE docs SET active=0 WHERE name=?", (name,))
            db.execute(
                "INSERT INTO docs VALUES(?,?,?,?,?,?)",
                (name, version, project, sha, int(active), len(parts)),
            )
            db.executemany(
                "INSERT INTO chunks(name,version,title,text,locator,kind) VALUES(?,?,?,?,?,?)",
                ((name, version, c["title"], c["text"], c["locator"], c["kind"]) for c in parts),
            )
            db.execute(
                "INSERT INTO audit(event,target,detail) VALUES('ingest',?,?)",
                (name, dump({"version": version, "digest": sha, "project": project})),
            )
        return dict(name=name, version=version, count=len(parts), project=project, active=active)

    def versions(self, name=None):
        with self.tx() as db:
            where = "WHERE name=?" if name else ""
            rows = db.execute(
                "SELECT name,version,project,count,active FROM docs "
                + where
                + " ORDER BY project,name,version DESC",
                (name,) if name else (),
            )
            return [dict(dict(row), active=bool(row["active"])) for row in rows]

    def document(self, name, version=None):
        with self.tx() as db:
            if version is None:
                version = db.execute(
                    "SELECT max(version) FROM docs WHERE name=?", (name,)
                ).fetchone()[0]
            rows = db.execute(
                "SELECT title,text,locator,kind FROM chunks WHERE name=? AND version=? ORDER BY id",
                (name, version),
            )
            result = [dict(c) for c in rows]
            if not result:
                raise KeyError(name)
            return result

    def index(self, dense_path="", *, cache=None):
        from .search import Index

        with self._lock, self.tx() as db:
            db.execute("BEGIN")
            rev = db.execute("SELECT max(seq) FROM audit WHERE event='ingest'").fetchone()[0]
            key = rev, dense_path
            if key not in self._cache:
                rows = db.execute("""SELECT id, c.name AS source, c.version, title, text, locator, kind, project
                    FROM chunks c JOIN docs USING(name,version) WHERE active=1 ORDER BY id""")
                self._cache = {key: Index([dict(c) for c in rows], dense_path, rev, cache=cache)}
            return self._cache[key]
