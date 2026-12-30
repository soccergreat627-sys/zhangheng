"Local evidence notebook. Only the library can supply the quoted source."

import json
import re
import sqlite3
import threading
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from engine.workbench.export import render

_BAD_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _text(value, field, limit=None):
    if not isinstance(value, str) or _BAD_TEXT.search(value):
        raise ValueError(f"{field}包含无效字符")
    if limit is not None and len(value) > limit:
        raise ValueError(f"{field}最多 {limit} 字")
    return value


def _topic(value):
    value = _text(value, "主题", 80).strip()
    if any(c in value for c in "\t\r\n"):
        raise ValueError("主题请写在同一行")
    return unicodedata.normalize("NFC", value)


def _fold(text):
    return unicodedata.normalize("NFKC", text).casefold()


def _number(value, minimum=0):
    if type(value) is not int or not minimum <= value < 2**63:
        raise ValueError("编号无效")
    return value


def _snapshot(row, row_id):
    """Freeze public fields only. Never ingest files, HTML or client-supplied quotes."""
    if not isinstance(row, dict) or not isinstance(row.get("doc"), dict):
        raise ValueError("找不到原文")
    if _number(row.get("id")) != row_id:
        raise ValueError("片段编号与原文不一致")
    doc = row["doc"]
    source = {"id": row_id, "doc": {}}
    for key in ("key", "title", "group", "code"):
        if key in doc:
            source["doc"][key] = _text(doc[key], "文档信息")
    if "count" in doc:
        source["doc"]["count"] = _number(doc["count"])
    for key in ("text", "locator", "path", "article"):
        if key in row:
            source[key] = _text(row[key], "片段")
    for key in ("position", "paragraph"):
        if key in row:
            source[key] = None if row[key] is None else _number(row[key])
    if "cell" in row:
        cell = row["cell"]
        if cell is not None and not isinstance(cell, (list, tuple)):
            raise ValueError("单元格位置无效")
        source["cell"] = None if cell is None else [_number(i) for i in cell]
    if not all(source["doc"].get(k, "").strip() for k in ("title", "key")):
        raise ValueError("缺少原文标题或文档编号")
    if not source.get("text", "").strip():
        raise ValueError("无法收藏空白原文")
    return source


def _stamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class EvidenceNotebook:
    """Only verified source rows can be saved. Writes require a matching edit time."""

    """A stable note id identifies one source in one topic and index revision."""

    def __init__(self, path, revision, library):
        self.revision = _text(str(revision) if type(revision) is int else revision, "索引版本")
        if not self.revision.strip():
            raise ValueError("请指定索引版本")
        self.library = library
        self._lock = threading.RLock()
        self._path = path
        self._memory = None
        self._closed = False
        try:
            if str(path) != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            else:
                self._memory = sqlite3.connect(":memory:", check_same_thread=False)
        except (sqlite3.Error, OSError, TypeError) as exc:
            raise ValueError("无法打开证据笔记库") from exc
        with self._transaction() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS evidence_notes64 (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    revision TEXT NOT NULL,
                    row_id INTEGER NOT NULL,
                    source TEXT NOT NULL,
                    note TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(revision, row_id, topic)
                )""")

    def close(self):
        with self._lock:
            if self._memory is not None:
                self._memory.close()
            self._closed = True

    @contextmanager
    def _transaction(self, write=False):
        try:
            with self._lock:
                if self._closed:
                    raise ValueError("证据笔记库已关闭")
                db = self._memory or sqlite3.connect(self._path, timeout=5)
                try:
                    with db:
                        db.row_factory = sqlite3.Row
                        if write:
                            # Protect the lookup and write across app instances.
                            db.execute("PRAGMA secure_delete=ON")
                            db.execute("BEGIN IMMEDIATE")
                        yield db
                finally:
                    if self._memory is None:
                        db.close()
        except sqlite3.IntegrityError as exc:
            raise ValueError("该主题下已有这条原文，请直接修改原笔记") from exc
        except sqlite3.Error as exc:
            raise ValueError("证据笔记库暂时不可用") from exc

    def _source(self, row_id):
        try:
            return _snapshot(self.library.row(row_id), row_id)
        except (LookupError, TypeError) as exc:
            raise ValueError("原文不存在") from exc

    @staticmethod
    def _decode(result):
        data = dict(result)
        row_id = _number(data["row_id"])
        source = _snapshot(json.loads(data.pop("source")), row_id)
        data["row"] = source
        return data

    def _check(self, item):
        try:
            item["stale"] = self._source(item["row_id"]) != item["row"]
        except ValueError:
            item["stale"] = True
        return item

    def _fetch(self, db, note_id):
        row = db.execute(
            "SELECT * FROM evidence_notes64 WHERE revision=? AND id=?",
            (self.revision, _number(note_id, 1)),
        ).fetchone()
        if row is None:
            raise ValueError("当前索引中没有这条笔记")
        return self._check(self._decode(row))

    def add(self, row_id, note="", topic=""):
        row_id = _number(row_id)
        note, topic = _text(note, "注释", 4000), _topic(topic)
        source = json.dumps(self._source(row_id), ensure_ascii=False, separators=(",", ":"))
        stamp = _stamp()
        with self._transaction(write=True) as db:
            existing = db.execute(
                "SELECT * FROM evidence_notes64 WHERE revision=? AND row_id=? AND topic=?",
                (self.revision, row_id, topic),
            ).fetchone()
            if existing is not None:
                item = self._check(self._decode(existing))
                if item["stale"]:
                    raise ValueError("原文已变化，请先核对并移除旧笔记")
                if note and item["note"] != note:
                    raise ValueError("该主题下已有这条原文，请直接修改原笔记")
                return item
            cur = db.execute(
                """
                INSERT INTO evidence_notes64
                    (revision, row_id, source, note, topic, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (self.revision, row_id, source, note, topic, stamp, stamp),
            )
            return self._fetch(db, cur.lastrowid)

    def list(self, query="", topic=""):
        terms = set(_fold(_text(query, "搜索词", 160)).split())
        topic = _topic(topic)
        with self._transaction() as db:
            records = db.execute(
                """
                SELECT * FROM evidence_notes64 WHERE revision=?
                ORDER BY updated_at DESC, id DESC""",
                (self.revision,),
            ).fetchall()
        topics = sorted({r["topic"] for r in records if r["topic"]}, key=_fold)
        items = []
        for record in records:
            if topic and record["topic"] != topic:
                continue
            item = self._decode(record)
            if terms:
                row = item["row"]
                fields = [item["topic"], item["note"], str(row["id"])]
                fields.extend(v for v in row.values() if isinstance(v, str))
                fields.extend(v for v in row["doc"].values() if isinstance(v, str))
                searchable = _fold("\0".join(fields))
                if not all(term in searchable for term in terms):
                    continue
            items.append(item)
        # Validate matches in document order to reuse Library's bounded view cache.
        # The response itself remains ordered by the last edit.
        for item in sorted(items, key=lambda note: note["row"]["doc"]["key"]):
            self._check(item)
        return dict(items=items, topics=topics, count=len(items), total=len(records))

    def export(self, fmt="docx", query="", topic=""):
        if fmt not in ("docx", "html"):
            raise ValueError("仅支持 docx 和 html 格式")
        items = self.list(query, topic)["items"]
        if not items:
            raise ValueError("当前筛选范围内没有可导出的笔记")
        if any(item["stale"] for item in items):
            raise ValueError("存在已变化或缺失的原文，请先核对并移除失效笔记")
        return render(fmt, items, self.revision, query.strip())

    def summary(self):
        with self._transaction() as db:
            rows = [
                dict(row)
                for row in db.execute(
                    "SELECT id, row_id, topic FROM evidence_notes64 WHERE revision=? "
                    "ORDER BY updated_at DESC, id DESC",
                    (self.revision,),
                )
            ]
        topics = sorted({row["topic"] for row in rows if row["topic"]}, key=_fold)
        return dict(total=len(rows), topics=topics, rows=rows)

    def _current(self, db, note_id, expected):
        if not isinstance(expected, str) or not expected:
            raise ValueError("缺少笔记版本，请刷新后重试。")
        current = self._fetch(db, note_id)
        if current["updated_at"] != expected:
            raise ValueError("这条笔记已在其他窗口修改，请先保留草稿，刷新后核对。")
        return current

    def update(self, id, note, topic, expected=None):
        note, topic = _text(note, "注释", 4000), _topic(topic)
        with self._transaction(write=True) as db:
            current = self._current(db, id, expected)
            if current["stale"]:
                raise ValueError("原文已变化，请核对后重新收藏")
            # Even where the system clock is coarse or has moved backwards,
            # every successful edit must invalidate the previous timestamp.
            stamp = _stamp()
            if stamp <= expected:
                stamp = (datetime.fromisoformat(expected) + timedelta(microseconds=1)).isoformat(
                    timespec="microseconds"
                )
            db.execute(
                "UPDATE evidence_notes64 SET note=?, topic=?, updated_at=? WHERE revision=? AND id=?",
                (note, topic, stamp, self.revision, id),
            )
            return self._fetch(db, id)

    def remove(self, id, expected=None):
        with self._transaction(write=True) as db:
            self._current(db, id, expected)
            db.execute(
                "DELETE FROM evidence_notes64 WHERE revision=? AND id=?", (self.revision, id)
            )
