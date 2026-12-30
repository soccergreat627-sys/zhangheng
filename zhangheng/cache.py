"""Checksummed, immutable local artifacts. Never unpickle a saved index."""

from __future__ import annotations

import io
import json
import os
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

# Increment for changes in splitting, hierarchy, safety rules, tokens or SQLite schema.
FORMAT = "document-index-v1"
BLOCK = 1024 * 1024


def key_for(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def model_key(folder):
    if not folder:
        return None
    root = Path(folder)
    if not root.is_dir():
        raise ValueError(f"模型目录不存在 {root}")
    objects = []
    for path in sorted(root.rglob("*")):
        if path.is_file():
            digest = sha256()
            with path.open("rb") as stream:
                while chunk := stream.read(BLOCK):
                    digest.update(chunk)
            objects.append((path.relative_to(root).as_posix(), digest.hexdigest()))
    return key_for(objects)


@contextmanager
def staged(path):
    """Only publish complete, flushed data. Keep temporary files on the same volume."""
    handle = NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(handle.name)
    try:
        with handle:
            yield handle
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


class Cache:
    """Keys include all inputs. Only the caller's trusted data directory may be used."""

    def __init__(self, folder):
        self.root = Path(folder) if folder is not None else None
        self.stats = dict(
            enabled=self.root is not None,
            snapshot_hit=False,
            documents_reused=0,
            documents_parsed=0,
            lexical_reused=0,
            dense_reused=0,
            dense_encoded=0,
            write_errors=0,
        )
        if self.root is not None:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def _read(self, key, destination, limit=None):
        if self.root is None:
            return False
        try:
            with (self.root / key).open("rb") as source:
                check = source.read(32)
                digest = sha256(key.encode())
                while chunk := source.read(BLOCK):
                    if limit is not None and destination.tell() + len(chunk) > limit:
                        return False
                    digest.update(chunk)
                    destination.write(chunk)
                return digest.digest() == check
        except OSError:
            return False

    def _save(self, key, source):
        if self.root is None:
            return
        try:
            with staged(self.root / key) as out:
                out.write(bytes(32))
                digest = sha256(key.encode())
                while chunk := source.read(BLOCK):
                    digest.update(chunk)
                    out.write(chunk)
                out.seek(0)
                out.write(digest.digest())
        except OSError:
            # A full cache or a racing publisher must not invalidate the live private DB.
            self.stats["write_errors"] += 1

    def get(self, key, limit=256 * BLOCK):
        buf = io.BytesIO()
        return buf.getvalue() if self._read(key, buf, limit) else None

    def put(self, key, data):
        self._save(key, io.BytesIO(data))

    def restore(self, key, db):
        if self.root is None or db.exists():
            return False
        db.parent.mkdir(parents=True, exist_ok=True)
        # Write only to the private per-run DB, never to an existing store.
        with db.open("xb") as output:
            valid = self._read(key, output)
        if not valid:
            db.unlink()
        self.stats["snapshot_hit"] = valid
        return valid

    def publish(self, key, store):
        if self.root is None:
            return
        # All writers target their own per-run file. Include every committed WAL page.
        with store.tx() as con:
            busy, _, _ = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if busy:
                return
        with store.path.open("rb") as source:
            self._save(key, source)
