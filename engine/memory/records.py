"Local event log, file checkpoints and a bounded, queryable projection of a conversation."

import json
import re
import unicodedata
import zlib

CANDIDATES = 24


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
        "question_facets",
        "slots",
        "is_correction",
        "inherited_facets",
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
    return load_record(zlib.decompress(blob))


def load_record(payload):
    """Read old event and frame payloads without rewriting the user database."""
    from engine.memory.compatibility import upgrade

    return upgrade(json.loads(payload))
