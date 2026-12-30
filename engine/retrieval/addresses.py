"Hybrid seed retrieval, optional BERT scoring, then bounded parent and table expansion."

from pathlib import Path

from engine.documents.coordinates import line_of


def drop(rt):
    return getattr(rt.context.task.model, "drop", "")


def project_line(d):
    return [Path(d["source"]).stem, line_of(d)]
