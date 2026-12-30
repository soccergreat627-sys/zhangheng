"Hybrid seed retrieval, optional BERT scoring, then bounded parent and table expansion."

from pathlib import Path

from metadata6 import line_of
from plan import weight


def drop(rt):
    return getattr(rt.context.task.model, "drop", "")


def project_line(d):
    return [Path(d["source"]).stem, line_of(d)]


__all__ = ["weight"]
