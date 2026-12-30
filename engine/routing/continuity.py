"""Recognize explicit changes of file, scope and topic."""

import json
import re

from engine.memory.records import CANDIDATES, normal, terms
from engine.routing.aliases import check_label as checked
from engine.routing.aliases import match_catalog, parse_label
from engine.routing.editions import Editions
from engine.routing.references import (
    CLEAN,
    EXCLUDE,
    Target,
    resolve_reference,
    revised,
    scrub,
)


def check_label(name):
    key = checked(name)
    if key in CLEAN:
        raise ValueError("不能使用会话命令作为简称")
    return key


def ranked_topic(self, text):
    gram = terms(text)
    if not gram:
        return
    expr = (
        "scope:"
        + self.j.scope(self.sid, self.floor)
        + " AND grams:("
        + " OR ".join('"' + g + '"' for g in sorted(gram, key=lambda x: (-len(x), x))[:50])
        + ")"
    )
    with self.j.db() as db:
        matches = db.execute(
            "SELECT events.frame FROM recall CROSS JOIN events ON events.id=recall.rowid WHERE recall MATCH ? AND rev=? AND sid=? AND epoch=? AND n<? ORDER BY rank LIMIT ?",
            (expr, *self.key, self.turn, CANDIDATES),
        ).fetchall()
    self.examined = len(matches)
    scored = []
    for row in matches:
        c = json.loads(row[0])
        score = sum(len(k) - 1 for k in gram & terms(c["focus"]))
        if score >= 2:
            scored.append((score, c["turn"], c))
    if not scored:
        return
    scored.sort(reverse=True)
    top = scored[0]
    if any(x[2]["project"] != top[2]["project"] and x[0] >= top[0] * 0.8 for x in scored[1:]):
        return
    return top[2]


def index_editions(router):
    router.editions = Editions(router.names)


def resolve_edition(router, query, m):
    q = scrub(query)
    if q in CLEAN:
        return Target("clear")
    saved = getattr(m, "aliases", {})
    setting = parse_label(query)
    if setting:
        label, _, head = setting
        # A request for the definition of a term does not register a document name.
        words = re.sub("《[^》]+》", "", head)
        if re.search(
            "什么|哪些|哪种|何种|如何|何时|是否|为何|为什么|怎么|谁|含义|何谓|何为|定义|指的是",
            words,
        ) or (
            not re.search(
                "这份|这部|这篇|这本|这项|该文件|这文件|简称|代号|起名|后[来面续]|以后|下文|暂时|暂定|我们|我把|以下|接下来|就叫|叫它|把|将|就用|先叫|先记",
                words + query[len(head) : len(head) + 2],
            )
            and (not head.strip().endswith("》") or re.search("[?？]$", query))
        ):
            return resolve_reference(router, query, m)
        try:
            check_label(label)
        except ValueError as err:
            return Target("stop", reason=str(err))
    if saved:
        focus = revised(q)

        def expand(match):
            project = saved.get(normal(match[1]))
            return "《" + project + "》" if project else match[0]

        full = re.sub("《([^《》]+)》", expand, focus)
        if full != focus:
            return resolve_reference(router, full, m)
        for name in saved:
            match = re.search(re.escape(name), focus, re.I)
            if match and re.search(
                "(?:" + EXCLUDE.pattern + r')\s*[“‘「『"]?$', focus[: match.start()]
            ):
                return Target("stop", reason="已排除该简称对应的文件，请指明要核查的资料。")
    if not setting and not any(k in normal(q) for k in router.keys if len(k) >= 5):
        redirect = router.editions.redirect(q, m)
        if redirect:
            return redirect
    return match_catalog(router, query, m)
