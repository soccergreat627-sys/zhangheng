"Document identity as a separate retrieval problem. No answer labels, response text or fixed corpus names."

import math
import re
import unicodedata
from bisect import bisect_left
from collections import defaultdict

from intent662 import PRONOUN, UNCERTAIN, marker, usable
from intent662 import Resolver as Prior
from journal64 import normal
from memory65 import DEFAULT
from resolve65 import YEAR, cancelled, fresh
from resolve65 import Resolver as Baseline
from resolve66 import DONT, STAY
from resolve66 import Resolver as Faceted
from revision661 import declaration
from route64 import ANOTHER, CLEAN, EXCLUDE, ORD, PREV, TURN, Target, number, scrub

NO = re.compile("别用|排除|不要|不选|不看|不用|不是|不叫|别选")

JUMP = re.compile(
    "切换|换到|改用|查找|切回|回到|改查|资料|文件|标题|题名|那[份本部]|版本|发文|[另换][一份本]|调出|翻到|再看|转到|转回"
)

EDITION = re.compile(
    "同年|同城|换[成年]|年份|发文|单位|机构|主管|版本|地区|文号|原[稿版]|年版|那版|哪版"
)

BREAK = re.compile("[。；！？?!;]")

BACK = re.compile("回[到看去]|上次|之前|最早|那本|先前|提过|回头|说回|翻回|早先|聊过")

COMPARE = re.compile("对照|比较|各自文件|对比")


def pairs(t):
    return {
        s[i : i + 2] for s in re.findall("[一-鿿a-zA-Z]+", t.lower()) for i in range(len(s) - 1)
    }


class Titles:
    """Search titles by adjacent pairs. Confirm with distinct runs, not just a top score."""

    def __init__(self, names):
        self.names = names
        post = self.post = defaultdict(set)
        for p, name in names.items():
            for term in sorted(pairs(name)):
                post[term].add(p)
        self.weights = {
            w: 1 + math.log((1 + len(names)) / (1 + len(ids))) for w, ids in post.items()
        }

    def lookup(self, s):
        raw = normal(s)
        keys = pairs(raw)
        by = defaultdict(set)
        for w in sorted(keys):
            for p in self.post.get(w, ()):
                by[p].add(w)
        rank = []
        for p, ws in by.items():
            if len(ws) < 3:
                continue
            name = self.names[p]
            # Year in a title controls edition only for title matching.
            if (
                YEAR.search(name)
                and YEAR.search(raw)
                and not set(YEAR.findall(name)) & set(YEAR.findall(raw))
            ):
                continue
            hits = sum(self.weights[w] for w in sorted(ws))
            i = 0
            longest = 0
            while i < len(name) - 1:
                j = i + 1
                while j <= len(name) and name[i:j] in raw:
                    j += 1
                longest = max(longest, j - i - 1)
                i += 1
            rank.append((hits, longest, p, len(ws)))
        rank.sort(reverse=True)
        if not rank:
            return "", []
        v, run, p, n = rank[0]
        close = [r[2] for r in rank if r[0] >= v * 0.78]
        if len(close) > 1 or run < 4 or (run < 6 and n < 5):
            return "", close
        return p, close


def witness(idx, text, options):
    """Score within scope. Words in all candidates and bare dates cannot choose a file."""
    options = tuple(dict.fromkeys(options))
    if len(options) < 2 or not getattr(idx, "cx61", None):
        return ""
    titles = {p: pairs(p) for p in options}
    score = {p: 0.0 for p in options}
    matches = {p: set() for p in options}
    for k in sorted(pairs(text)):
        seq = idx.posts.get(k, ())
        if not seq:
            continue
        found = []
        for p in options:
            if p not in idx.cx61.files:
                return ""
            first, end = idx.cx61.files[p]
            j = bisect_left(seq, (first,))
            if j < len(seq) and seq[j][0] < end or k in titles[p]:
                found.append(p)
        if len(found) != 1:
            continue
        p = found[0]
        score[p] += min(6, math.log((len(idx.docs) + 1) / (1 + len(seq))))
        matches[p].add(k)
    a, b = sorted(score, key=score.get, reverse=True)[:2]
    if len(matches[a]) >= 3 and score[a] - score[b] >= 10 and score[a] >= 2 * (score[b] + 1):
        return a
    return ""


class Resolver(Prior):
    def __init__(self, catalog, idx=None, budget=DEFAULT):
        super().__init__(catalog, idx, budget)
        self.search = Titles(self.names)

    def choose(self, query, m):
        q = scrub(unicodedata.normalize("NFKC", query))
        t, channel = self.propose(q, m)
        if t.project and hasattr(m, "next_trail"):
            del m.next_trail
        # Dirty turns never carry inferred conditions or numeric values.
        if m.dirty and t.mode == "follow":
            t.prev = None
        previous = getattr(m, "previous_decision", {})
        old = (m.head or {}).get("project") if not m.dirty else m.last_scope
        trusted = bool(
            t.project
            and (
                t.mode in ("explicit", "named", "number", "nickname", "first", "previous")
                or channel == "title"
                or (t.mode == "follow" and t.project == old and previous.get("anchored"))
            )
        )
        meta = m.scope_decision = dict(
            mode=t.mode,
            channel=channel,
            anchored=trusted,
            fromPending=bool(m.trail),
            candidates=len(getattr(m, "next_trail", {}).get("ids", [])),
        )
        label = getattr(m, "label", None)
        if label and label[0] == t.project and self.explicit(q) == t.project:
            meta["declared"] = [normal(label[1]), label[0]]
        return t

    def propose(self, q, m):
        if not q or q in CLEAN or cancelled(q) or "清空上下文" in q:
            return self.route(q, m), "control"
        old = m.last_scope if m.dirty else (m.head or {}).get("project")
        mark = marker(q)
        if mark:
            prefix = q[: mark.start()]
            name = mark[1]
            if "《" in prefix or TURN.search(prefix) or self.explicit(prefix):
                return self.bind_name(q, m, mark), "user"
            part = BREAK.split(prefix)[-1]
            p, candidates = self.search.lookup(part)
            if NO.search(part):
                return Target("stop", reason="不能给已排除的资料命名。"), "negative"
            if not p and len(candidates) > 1 and not PRONOUN.search(part):
                return self.ask_more(m, candidates, []), "ambiguous"
            if not p and old and (PRONOUN.search(prefix) or len(prefix) < 12):
                p = old
            if p:
                if not usable(name, m.aliases, self.exact, p):
                    return Target("stop", reason="该简称不可用或已有对应资料。"), "collision"
                rest = scrub(q[mark.end() :].lstrip("。；;，,：: "))
                if "《" in rest or TURN.search(rest):
                    return Target("stop", reason="请先指定单份文件。"), "conflict"
                m.label = p, name
                if not rest:
                    m.label_only = True
                    return Target("stop", reason="本会话已登记简称“" + name + "”。"), "name"
                return fresh(p, m, "nickname", rest), "name"
            if m.trail:
                return self.bind_name(q, m, mark), "candidate"
            if JUMP.search(prefix):
                return Target("stop", reason="还不能确认简称对应的文件。"), "ambiguous"
        if "《" in q or self.explicit(q) or ORD.search(q) or PREV.search(q) or ANOTHER.search(q):
            return self.route(q, m), "user"
        if TURN.search(q):
            out = self.route(q, m)
            if not out.project and out.mode == "stop" and not EXCLUDE.search(q):
                p = declaration(m, number(TURN.search(q)[1]))
                if p in self.names:
                    return Target("number", p, None, q), "declaration"
            return out, "turn"
        if any(k in normal(q) for k in m.aliases):
            return self.route(q, m), "label"
        if DONT.search(q) and STAY.search(q):
            return Faceted.decide(self, q, m), "withdraw"
        if COMPARE.search(q):
            return self.route(q, m), "compare"
        lead = BREAK.split(q)[0]
        title, ties = self.search.lookup(lead)
        if UNCERTAIN.search(q) and (
            JUMP.search(q) or re.search("哪[本份部]|题名|几份|两份|分不清", q)
        ):
            if len(ties) > 1:
                return self.ask_more(m, ties, []), "ambiguous"
            if not title:
                return Target("stop", reason="文件还不唯一，请补充地区、机构或版本。"), "ambiguous"
        if title and title != old and not NO.search(lead) and (JUMP.search(lead) or not old):
            return fresh(title, m, "alias", q), "title"
        if m.trail or EDITION.search(lead) and not title:
            f = self.facets(q, m)
            if f:
                return f, "facet"
        # V6.5 remains the primary resolver. A file switch inferred from a homonym
        # needs support in the proposed file when it conflicts with the active file.
        out = Baseline.route(self, q, m)
        if out.mode not in ("alias", "stop", "follow", "topic") or getattr(m, "label", None):
            return out, "prior"
        if EXCLUDE.search(q) or m.trail or getattr(m, "next_trail", None):
            return out, "prior"
        if not old and (JUMP.search(lead) or not m.positions):
            return out, "prior"
        if (
            out.mode == "alias"
            and out.project != old
            and old
            and not JUMP.search(lead)
            and not title
        ):
            support = witness(self.idx, q, [old, out.project])
            if support == old:
                return Target("follow", old, m.latest(old), q), "body"
        if (
            out.mode == "stop"
            and (EDITION.search(lead) or JUMP.search(lead))
            and not BACK.search(q)
        ):
            return out, "prior"
        if BACK.search(q) or m.dirty or out.mode == "stop":
            choices = list(
                dict.fromkeys(
                    [p for p in [out.project, old, *m.aliases.values(), *m.positions] if p]
                )
            )[: self.budget.files]
            support = witness(self.idx, q, choices)
            if support and support != out.project:
                return fresh(support, m, "topic", q), "history-body"
            if (
                not support
                and old
                and out.mode == "stop"
                and not m.trail
                and not JUMP.search(q)
                and not BACK.search(q)
            ):
                return Target("follow", old, None, q), "active"
        return out, "prior"
