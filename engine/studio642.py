"""Recognize explicit changes of file, scope and topic."""

import json
import re

from edition642 import Editions
from journal64 import CANDIDATES, normal, terms
from reference641 import CatalogRouter, parse_label
from reference641 import check_label as checked
from route64 import CLEAN, EXCLUDE, Router, Target, revised, scrub


def check_label(name):
    key = checked(name)
    if key in CLEAN:
        raise ValueError("不能使用会话命令作为简称")
    return key


class GuardedRouter(CatalogRouter):
    def __init__(self, catalog, idx=None):
        self.idx = idx
        super().__init__(catalog)
        self.editions = Editions(self.names)

    def initial(self, query, m):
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
                return Router.choose(self, query, m)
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
                return Router.choose(self, full, m)
            for name in saved:
                match = re.search(re.escape(name), focus, re.I)
                if match and re.search(
                    "(?:" + EXCLUDE.pattern + r')\s*[“‘「『"]?$', focus[: match.start()]
                ):
                    return Target("stop", reason="已排除该简称对应的文件，请指明要核查的资料。")
        if not setting and not any(k in normal(q) for k in self.keys if len(k) >= 5):
            redirect = self.editions.redirect(q, m)
            if redirect:
                return redirect
        return super().choose(query, m)

    def choose(self, query, m):
        # Canonicalize inverse declarations before consulting the title router.
        # Never store a guessed alias from a question about the definition of a term.
        if re.match(r"^(?:以后|后面|之后|接下来|下文|我们|我|今后|后续)", query):
            match = re.fullmatch(
                r'[^《，。？！?]{1,14}?[“「『"]([^”」』"]{2,12})[”」』"]\s*(?:就)?(?:是|代表|指的是|指|表示|代指|对应)\s*《([^》]+)》(?:[。，,、；; ]*)(.*)',
                query,
            )
            if match:
                label, title, body = match.groups()
                query = "把《" + title + "》简称为“" + label + "”。" + body
        out = self.initial(query, m)
        if out.mode == "clear":
            return out
        q = scrub(query)
        # Do not silently carry a previous article, entity or amount to a different
        # question just because both questions refer to the same document.
        if out.prev and out.mode in (
            "number",
            "first",
            "alias",
            "previous",
            "topic",
            "nickname",
            "explicit",
        ):
            if len(out.rest) >= 14 and not re.search(
                "本条|该条|这条|这一条|上一条|下一条|上一个|同一条|原问题|其余|同样|那几|这几|不变|重答|重查|还是那|沿用|照旧|同上|原顺序|第.{1,4}项",
                out.rest,
            ):
                out.prev = dict(
                    out.prev, article="", articles=[], anchors=[], slots={}, axes64=[], focus=""
                )
        if out.mode in ("follow", "stop") and not getattr(m, "label", None):
            from reference641 import UNRELATED
            from route64 import ANOTHER, BACK, FIRST, ORD, PREV, TURN

            if (
                "《" in q
                or any(rx.search(q) for rx in [ORD, TURN, PREV, ANOTHER, FIRST, UNRELATED, EXCLUDE])
                or re.search(
                    "上一条|下一条|本条|该条|清空|重置|重答|同一条|哪份|换文件|另一份|版本|该文件|这份|对照|比较|忽略",
                    q,
                )
                or any(k in normal(q) for k in m.aliases)
                or len(q) < 5
            ):
                return out
            # Recover only a file identity after retrieval failed. No evidence, answer,
            # actor, numbers, article pointers or topics survive the failed turn.
            failed = getattr(m, "last_scope", "") if m.dirty else ""
            if (
                failed
                and failed in self.names
                and not BACK.search(q)
                and ((out.mode == "stop" and "当前没有可靠" in out.reason) or out.mode == "follow")
            ):
                out = Target("follow", failed, None, q)
            if not getattr(self.idx, "cx61", None) or len(m.positions) < 2:
                return out
            if out.mode == "stop" and not (BACK.search(q) and "当前没有可靠" in out.reason):
                return out
            from context61 import contrast

            fs = list(m.positions)[:8]
            frames = [c for c in m.recent if c["project"] in fs]
            p, margin, count, ratio = contrast(self.idx, q, fs, frames)
            cue = bool(BACK.search(q))
            if (
                count >= (2 if cue else 4)
                and margin >= (3 if cue else 8.3)
                and ratio >= (1.4 if cue else 2.0)
                and p != out.project
            ):
                out = Target(
                    "alias",
                    p,
                    dict(
                        m.latest(p),
                        article="",
                        articles=[],
                        anchors=[],
                        slots={},
                        axes64=[],
                        focus="",
                    ),
                    q,
                )
        return out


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
