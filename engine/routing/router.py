"Resolve document mentions before routing edits. Never bind a new name from adjacency alone."

import re
from collections import defaultdict
from functools import lru_cache
from math import log

from engine.memory.records import normal, terms
from engine.routing.candidates import cancelled, fresh
from engine.routing.declarations import DENY, PRONOUN, UNCERTAIN, explicit, marker, usable
from engine.routing.history import NO_NAME, affirmative, resolve_from_history
from engine.routing.references import (
    CLEAN,
    EXCLUDE,
    ORD,
    PREV,
    TURN,
    Target,
    scrub,
)
from engine.routing.selection import BACK, COMPARE, record_selection, witness
from zhangheng.search import risky

MOVE = re.compile(
    "另[外一本份]|出自|[换翻调切转找回]到|改查|换查|看回|再翻|先查|先看|摘自|按.{1,10}[市县区省]|文档|规划|政策|条例|[稿案]本|文件|资料"
)

LOC = re.compile(r"[\u4e00-\u9fff]{2,8}(?:自治区|自治县|自治州|省|市|县|区|旗|镇)")

NAV = re.compile(
    r"版本|年版|印发|修订|颁布|地区|发文|机构|同城|同年|换[到成本份回]|另一|第.{1,4}份|回到|转回|翻回|再查|翻到|之前|早先|原来那"
)


def token(s):
    return normal(re.sub("[〇○Ｏ]", "零", s).replace("二〇", "二零"))


def grams(s, n=3):
    return set(s[i : i + n] for i in range(len(s) - n + 1))


class Registry:
    """Character spans anchored in titles. Require a unique geographical or long topical match."""

    def __init__(self, keys):
        self.names = {p: token(p) for p in keys}
        self.lookup = defaultdict(set)
        for p, t in self.names.items():
            for a in grams(t):
                self.lookup[a].add(p)
        self.weight = {a: log((len(keys) + 2) / (1 + len(b))) for a, b in self.lookup.items()}

    def resolve(self, text, declare=False):
        raw = token(text)
        ids = defaultdict(list)
        for a in sorted(grams(raw)):
            for p in self.lookup.get(a, ()):
                ids[p].append(a)
        results = []
        for p, parts in ids.items():
            title = self.names[p]
            geo = [
                a
                for a in parts
                if LOC.fullmatch(a)
                and a in title[:11]
                and not re.search("城市|地区|县市|城区|区域|乡镇|全市|全县|园区", a)
            ]
            run = max(
                (
                    k
                    for k in range(min(22, len(title)), 2, -1)
                    if any(v in raw for v in grams(title, k))
                ),
                default=0,
            )
            if not geo and run < 5:
                continue
            if re.search(r"(?:19|20)\d\d年?版", text) and re.search(r"(?:19|20)\d\d", title):
                if not set(re.findall(r"(?:19|20)\d\d", title)) & set(
                    re.findall(r"(?:19|20)\d\d", text)
                ):
                    continue
            score = sum(self.weight[a] for a in parts) + run * 1.6 + 10 * bool(geo)
            results.append((score, p, run, len(parts), bool(geo)))
        if not results:
            return ""
        results.sort(reverse=True)
        score, p, run, n, geo = results[0]
        if len(results) > 1 and (score < results[1][0] * 1.18 or score - results[1][0] < 7):
            return ""
        if geo and (n >= 2 or declare or (len(raw) <= 12 and MOVE.search(text))):
            return p
        if run >= 8 or (n >= 5 and run >= 5 and MOVE.search(text)):
            return p
        return ""


@lru_cache(maxsize=4)
def registry(keys):
    return Registry(keys)


from engine.memory.journal import DEFAULT
from engine.routing.aliases import index_title_terms
from engine.routing.candidates import Catalog
from engine.routing.continuity import index_editions
from engine.routing.references import index_names
from engine.routing.selection import Titles


class DocumentRouter:
    """Pick a scope, then record how it was established. No model call or UI interaction."""

    def __init__(self, catalog, idx=None, budget=DEFAULT):
        self.idx = idx
        self.budget = budget
        index_names(self, catalog)
        index_title_terms(self)
        index_editions(self)
        self.titles = Catalog(self.names)
        self.grams = {p: terms(t) for p, t in self.names.items()}
        self.search = Titles(self.names)
        self.registry = registry(tuple(sorted(self.names)))

    def choose(self, query, m):
        t = record_selection(self, query, m, self.propose)
        d = m.scope_decision
        if d["channel"] == "explicit_declaration":
            d["anchored"] = True
            if getattr(m, "label", None) and t.project == m.label[0]:
                d["declared"] = [normal(m.label[1]), t.project]
        return t

    def propose(self, q, m):
        if (
            not q
            or q in CLEAN
            or cancelled(q)
            or risky(q)
            or getattr(self, "plain", False)
            or "清空上下文" in q
        ):
            return resolve_from_history(self, q, m)
        refs = re.findall("《([^》]+)》", q)
        mark = marker(q)
        if len(refs) > 1 or COMPARE.search(q) or TURN.search(q):
            return resolve_from_history(self, q, m)
        prefix = q[: mark.start()] if mark else q
        old = m.last_scope if m.dirty else (m.head or {}).get("project")
        clean = affirmative(prefix)
        if refs or mark or MOVE.search(clean) or not old:
            # Matching a region or spelling variant alone is weaker than a literal full title.
            exact = explicit(self, prefix)
            title = exact or self.registry.resolve(refs[0] if refs else clean, bool(mark))
            if (
                title
                and not DENY.search(prefix)
                and not EXCLUDE.search(prefix)
                and not UNCERTAIN.search(prefix)
            ):
                if mark:
                    if not usable(mark[1], m.aliases, self.exact, title):
                        return Target("stop", reason="简称存在冲突，无法登记。"), "ambiguous"
                    tail = scrub(q[mark.end() :])
                    if not tail or "《" in tail:
                        return resolve_from_history(self, q, m)
                    m.label = title, mark[1]
                    return fresh(title, m, "nickname", tail), "explicit_declaration"
                if refs:
                    if exact:
                        return resolve_from_history(self, q, m)
                    rest = scrub(q.split("》", 1)[1]) or scrub(q.split("《", 1)[0])
                    if rest:
                        return fresh(title, m, "alias", rest), "title"
                elif not exact and (title != old or not old):
                    return fresh(title, m, "alias", q), "title"
            if (
                mark
                and not refs
                and not exact
                and not title
                and not PRONOUN.search(prefix)
                and LOC.search(prefix)
            ):
                return Target(
                    "stop", reason="无法唯一确定简称对应的文件，请补充标题。"
                ), "ambiguous"
        if refs or mark or explicit(self, q):
            return resolve_from_history(self, q, m)
        hit = normal(affirmative(q))
        aliases = {a: p for a, p in m.aliases.items() if a in hit}
        candidates = {p for a, p in aliases.items() if not any(a != b and a in b for b in aliases)}
        if len(candidates) == 1 and not DENY.search(clean) and not EXCLUDE.search(clean):
            p = next(iter(candidates))
            return fresh(p, m, "nickname", q), "user"
        if (
            BACK.search(q)
            and not m.trail
            and not DENY.search(clean)
            and not PREV.search(q)
            and not ORD.search(q)
        ):
            opts = list(dict.fromkeys([x for x in [old, *m.positions, *m.aliases.values()] if x]))[
                : self.budget.files
            ]
            support = witness(getattr(self, "idx", None), clean, opts)
            if support and support != old:
                return fresh(support, m, "topic", q), "history-body"
        t, mode = resolve_from_history(self, q, m)
        if (
            old
            and not m.trail
            and not getattr(m, "next_trail", None)
            and not (
                aliases
                or refs
                or NAV.search(q)
                or EXCLUDE.search(q)
                or NO_NAME.search(q)
                or PREV.search(q)
                or ORD.search(q)
            )
        ):
            # A body-derived homonym cannot displace a recently identified document.
            if (
                t.project
                and t.project != old
                and t.mode in ("alias", "topic")
                and mode != "title"
                and not MOVE.search(q)
            ):
                if witness(getattr(self, "idx", None), q, [old, t.project]) != t.project:
                    return Target(
                        "follow", old, None if m.dirty else m.latest(old), q
                    ), "continuation"
        return t, mode
