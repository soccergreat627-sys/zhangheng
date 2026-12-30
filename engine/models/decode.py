"One compact structured read. Fail closed on duplicate or ambiguous fields."

import math

from engine.models.response import align_fields, unwrap


def decode(rec, q):
    if not isinstance(rec, dict):
        return None
    values = unwrap(rec, q)
    if values is None and set(rec) == {"answer"} and type(rec["answer"]) in (str, float, int):
        values = [rec["answer"]]
    if values is None and rec and not set(rec).intersection(("a", "answer")):
        values = align_fields(rec, q)
    if type(values) in (str, float, int):
        values = [values]
    if type(values) != list or len(values) > 8:
        return None
    if any(v is None for v in values):
        return []
    if any(
        type(v) not in (str, int, float) or (type(v) == float and not math.isfinite(v))
        for v in values
    ):
        return None
    return [str(v) for v in values]
