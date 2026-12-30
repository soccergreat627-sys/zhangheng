"Document-bounded BM25 with the same global statistics, term order and tie break."

from bisect import bisect_left
from collections import Counter
from math import log

from zhangheng.search import compact, grams


class LocalIndex:
    def __init__(self, index, project):
        self.raw = index
        self.project = project
        slots = [i for i, d in enumerate(index.docs) if d["project"] == project]
        self.bounds = (
            (slots[0], slots[-1] + 1) if slots and slots[-1] - slots[0] + 1 == len(slots) else None
        )

    def __getattr__(self, k):
        return getattr(self.raw, k)

    def bm25(self, query, project=None):
        idx = self.raw
        if project != self.project or not self.bounds:
            return idx.bm25(query, project)
        lo, hi = self.bounds
        scores = Counter()
        for term in sorted(set(grams(compact(query)))):
            postings = idx.posts.get(term, ())
            if not postings:
                continue
            left = bisect_left(postings, (lo,))
            right = bisect_left(postings, (hi,), lo=left)
            idf = log(1 + (len(idx.docs) - len(postings) + 0.5) / (len(postings) + 0.5))
            for k in range(left, right):
                i, tf = postings[k]
                scores[i] += (
                    idf * (tf * 2.4) / (tf + 1.4 * (0.45 + 0.55 * idx.lengths[i] / idx.avg))
                )
        return sorted(scores, key=lambda i: (-scores[i], i))
