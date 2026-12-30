"Preserve exact spans and column coordinates. Limit low relevance context and reconcile shared numbers."

from engine.evidence.quantities import words


def restrict(records, q, axes, task, wide):
    # Avoid detaching row headers, leads and cross references. Prune only the low-rank tail.
    if (
        wide
        or len(records) < 6
        or any(d["id"] in task.index.context_index.info for d, t, h in records)
    ):
        return records
    seen = set()
    for d, t, h in records[:3]:
        seen.update(words(h))
    query = words(q)
    if len(query & seen) < 4:
        return records
    selected = []
    chars = 0
    for j, (d, t, h) in enumerate(records):
        shared = words(h) & query
        if j >= 4 and chars > 380 and (not shared or not shared - seen and len(shared) <= 3):
            continue
        if j >= 6 and chars > 650 and not shared - seen:
            continue
        selected.append((d, t, h))
        seen.update(shared)
        chars += len(h)
    return selected
