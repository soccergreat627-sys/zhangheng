"An instance-local posting list accelerator for the read-only public snapshots."

from collections import Counter
from types import SimpleNamespace

from engine.retrieval.lexical import LocalIndex


def accelerate(index):
    if getattr(index, "_fast_postings", False):
        return index
    old = index.bm25
    first = {}
    count = Counter()
    end = {}
    for i, d in enumerate(index.docs):
        p = d["project"]
        first.setdefault(p, i)
        end[p] = i + 1
        count[p] += 1
    # The public snapshot builder appends each file's rows together, in ascending
    # index order. A fragmented document still uses the baseline function.
    handles = {}
    for p in first:
        if end[p] - first[p] != count[p]:
            continue
        handles[p] = SimpleNamespace(raw=index, project=p, bounds=(first[p], end[p]))

    def lookup(query, project=None):
        if project not in handles:
            return old(query, project)
        return LocalIndex.bm25(handles[project], query, project)

    index.bm25 = lookup
    index._fast_postings = True
    return index
