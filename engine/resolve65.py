"A version-aware, set-valued document resolver. No model or reference labels at inference."

import re
import unicodedata
from collections import defaultdict
from functools import lru_cache

from journal64 import normal, terms
from reference641 import UNRELATED
from route64 import (
    ANOTHER,
    CLEAN,
    EDIT,
    EXCLUDE,
    FIRST,
    GENERAL,
    ORD,
    PREV,
    TURN,
    Router,
    Target,
    revised,
    scrub,
)
from studio642 import GuardedRouter, check_label

YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")

CANCEL = re.compile(
    r"暂时不|不找了|不看了|先不问|算了|换个话题|下次再|谢谢|您好|^你好$|^没事|^好了|^明白了|^好的$"
)

MULTI = re.compile(r"对比|比较|两份|差异|区别|分别看|对照")

RELATIVE = re.compile(
    r"还是|同一|同个|那个|那份|那部|那家|这家|一版|年度|年版|那版|那年|改|换|切|回|刚才|另外|用|看|查|找|翻|当时|早先|原来|重来"
)

DIVERT = re.compile(r"另[一外]|切到|转到|换[个一本部份]|换话题|暂且不|先放|先搁|先看")

REFER = re.compile(
    r"前面|上次|早先|之前|起初|最初|谈过|提到|说起|刚才|开头|那次|当时|回到|找回|说回|翻回|回去|回看|最早|第一回"
)

GENERIC = GENERAL | set(
    "材料 有关 方面 相关 关于 通用 各类 资格 这份 那份 哪份 请问 需要 哪个 什么 办理 哪些 递交 发生 受理 具体 时候 及其 之前 之后 什么 这个 那个 这些 有没有 文件 通知 文档 期限 规定 负责 法律 今天 原文 多少 那边 能否 提交 还有 还是 就是 机关 部门 主管 的是 国家 人民 暂行 试行 年度".split()
)

jurisdiction = re.compile(r"[\u4e00-\u9fff]{2,6}?(?:特别行政区|自治州|市|县|省|区|州)")

SWITCH = re.compile(
    r"换|改|切|翻|转|说回|回到|回看|另[一外]|先查|找|再看|看下|我要问|说的是|指的是"
)

QUESTION = re.compile(
    r"多少|几[个年月日天时分元人次岁]|怎么|多久|如何|什么|怎样|哪|是否|能否|谁|可不可以|要不要|能不能|是不是|条件|材料|标准|原文|限额"
)

NAMED = re.compile(
    r'(?:称[作为]|叫做?|改叫|取名|命名|记作|标成|简写(?:为|成)|简称(?:为|叫)?|代号(?:是|为)?|备注(?:成|为)?|记为|叫它|唤作|起名(?:叫)?)\s*[“「『"‘]([一-鿿a-zA-Z0-9_-]{2,12})[”」』"’]'
)

INVERSE = re.compile(
    r'[“「『"‘]([一-鿿a-zA-Z0-9_-]{2,12})[”」』"’]\s*(?:就)?(?:是|指的是|指|对应|表示|代表|代指)\s*《([^》]+)》'
)

FOLLOW = re.compile(
    r"前者|后者|该[条项章款]|这[条点项里个]|刚才|上[一条个]|同[样一]|那[个条些项几]|照[旧前]|不变|第.{1,3}项|重新|接着"
)


def cancelled(q):
    return bool(UNRELATED.search(q) or CANCEL.search(q))


def edit_prefix(q):
    m = re.search(
        r"(?:搞错了?|写错了?|说反了?|不对|看错了?|记混了?|错了|更正|纠正|说错了?|改[选查用看问]|改成|改为|实际是|其实是|应该是|而是)[。，,、 ]*",
        q,
    )
    if m and q[m.end() :]:
        return q[m.end() :]
    return revised(q)


def fresh(p, m, mode, rest, prev=None):
    prev = prev or m.latest(p)
    if prev and len(rest) >= 14 and not FOLLOW.search(rest):
        prev = dict(prev, article="", articles=[], anchors=[], axes64=[], focus="", slots={})
    return Target(mode, p, prev, scrub(rest))


class Catalog:
    """Find maximal disjoint title spans, retaining tied candidates, years and rare qualifiers."""

    def __init__(self, names):
        self.names = names
        self.post = defaultdict(set)
        self.years = defaultdict(set)
        for p, t in names.items():
            for k in terms(t):
                if len(k) == 2:
                    self.post[k].add(p)
            for y in YEAR.findall(t):
                self.years[y].add(p)

    @lru_cache(2048)
    def extract(self, text):
        clues = []
        for span in re.findall("[一-鿿a-zA-Z0-9]+", unicodedata.normalize("NFKC", text).lower()):
            start = 0
            while start < len(span) - 1:
                y = YEAR.match(span, start)
                if y:
                    clues.append((y[0], frozenset(self.years.get(y[0], ()))))
                    start = y.end()
                    continue
                pair = span[start : start + 2]
                if re.search("[0-9]", pair) or pair not in self.post:
                    start += 1
                    continue
                pool = self.post[pair]
                end = start + 2
                while end < len(span) and not span[end].isdigit():
                    matched = {p for p in pool if span[start : end + 1] in self.names[p]}
                    if not matched:
                        break
                    end += 1
                    pool = matched
                word = span[start:end]
                if word not in GENERIC and not word.isdecimal():
                    clues.append((word, frozenset(pool)))
                start = end if word not in GENERIC else start + 1
        # A year is edition evidence only in the absence of an event-date expression.
        return tuple(
            dict.fromkeys(
                (w, t)
                for w, t in clues
                if not (
                    YEAR.fullmatch(w)
                    and re.search(
                        w
                        + r"年(?:前|后|度?的?(?:申请|参保|购买|毕业|入职|登记|收入|出生|参加|缴纳)|至|起|以来|内|\d)",
                        text,
                    )
                )
            )
        )

    def resolve(self, clues, m, carry, relative):
        if not clues:
            return None
        # Hard constraints precede term similarity. Weak fragments cannot overrule a year or jurisdiction.
        constraints = []
        size = 0
        for w, t in clues:
            if YEAR.fullmatch(w) or len(w) >= 3 or len(t) <= max(4, len(self.names) // 12):
                constraints.append((w, t))
        if not constraints:
            return None
        pre = set(carry.get("ids", ())) & self.names.keys()
        if pre:
            constrained = [(w, t) for w, t in constraints if t & pre]
            if constrained and all(
                t & pre or (len(w) < 3 and not YEAR.fullmatch(w)) for w, t in constraints
            ):
                constraints = constrained
            elif not relative:
                pre = set()
        pool = set(pre or self.names)
        for word, t in sorted(
            constraints, key=lambda k: (not YEAR.fullmatch(k[0]), -len(k[0]), len(k[1]))
        ):
            if pool & t:
                pool.intersection_update(t)
                if not YEAR.fullmatch(word):
                    size += len(word)
            elif YEAR.fullmatch(word) or len(word) >= 3:
                # Do not force a stale candidate onto a contradiction.
                return (set(), 0, False)
        if pre:
            size += carry.get("support", 0)
        years = {w for w, t in constraints if YEAR.fullmatch(w)}
        if len(pool) == 1 and relative and m.head and not pre and years and not size:
            parent = self.names[m.head["project"]]
            base = terms(YEAR.sub("", parent))
            other = terms(YEAR.sub("", self.names[next(iter(pool))]))
            if base and len(base & other) / len(base | other) > 0.5:
                size = 5
        if len(pool) > 1 and relative and m.head and not pre:
            # Elliptical edit: identify a sibling with the same remaining title, independently
            # of its position in the result list. Reject ties between institutions or editions.
            parent = self.names[m.head["project"]]
            base = terms(YEAR.sub("", parent))
            scores = []
            for p in sorted(pool):
                title = self.names[p]
                grams = terms(YEAR.sub("", title))
                likeness = len(grams & base) / max(1, len(grams | base))
                if (
                    not years
                    and YEAR.search(parent)
                    and YEAR.search(title)
                    and not set(YEAR.findall(parent)) & set(YEAR.findall(title))
                ):
                    likeness *= 0.56
                if likeness >= 0.36:
                    scores.append((likeness, p))
            scores.sort(reverse=True)
            if scores and (len(scores) == 1 or scores[0][0] - scores[1][0] > 0.105):
                pool = {scores[0][1]}
                size = max(size, 5)
        return pool, size, bool(pre)


class Resolver(GuardedRouter):
    def __init__(self, catalog, idx=None, budget=None):
        super().__init__(catalog, idx)
        self.titles = Catalog(self.names)
        self.budget = budget

    def declaration(self, q, m):
        act = NAMED.search(q)
        inv = INVERSE.search(q)
        if not (inv or act):
            return
        marker = inv or act
        head = q[: marker.start()]
        titles = re.findall("《([^》]+)》", head)
        if re.search(
            "什么|哪些|为什么|何谓|称呼|哪种|如何|定义|指的是|怎样|含义|是否|怎么|何种",
            re.sub("《[^》]+》", "", head),
        ):
            return
        if not (
            inv
            or titles
            or re.search(
                "份|这部|这本|该文|之后|以下简称|以后|后面|接下来|用名|简称|它|下文|那部|代号",
                head + marker[0],
            )
        ):
            return
        if len(titles) > 1:
            return Target("stop", reason="本轮涉及多份文件，不能唯一登记简称。")
        label = marker[1]
        try:
            key = check_label(label)
        except ValueError as ex:
            return Target("stop", reason=str(ex))
        if inv or titles:
            title = inv[2] if inv else titles[-1]
            opts = self.exact.get(normal(title), set())
            p = next(iter(opts)) if len(opts) == 1 else None
        elif TURN.search(head):
            p = Router.choose(self, head, m).project
        else:
            p = m.head["project"] if m.head and not m.dirty else None
        if not p:
            return Target("stop", reason="须先确认登记简称对应的文件。")
        if key in self.exact or m.aliases.get(key, p) != p:
            return Target("stop", reason="简称与原有名称冲突。")
        rest = scrub(q[marker.end() :].lstrip("吧呢了。；;，,：: "))
        if "《" in rest or TURN.search(rest):
            return Target("stop", reason="请分开登记简称和切换资料。")
        m.label = p, label
        if not rest:
            m.label_only = True
            return Target("stop", reason="已将“" + label + "”绑定到《" + p + "》，仅限本会话。")
        return fresh(p, m, "nickname", rest)

    def pending(self, m, ids, support, age):
        if self.budget.pending and age <= self.budget.pending and 1 < len(ids) <= 80:
            m.next_trail = dict(ids=sorted(ids), age=age, support=min(80, support))
        return Target(
            "stop",
            reason="有多份相似资料。请补充地区、年份、发文单位或标题关键词。"
            if ids
            else "文件线索冲突或没有匹配版本，请补充标题。",
        )

    def fallback(self, query, m):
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

            fs = list(m.positions)[: self.budget.files]
            if len(fs) < 2:
                return out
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

    def route(self, query, m):
        q = scrub(unicodedata.normalize("NFKC", query))
        raw = normal(q)
        if q in CLEAN:
            return Target("clear")
        if not q or (cancelled(q) and "《" not in q):
            return Target("stop", reason="暂不沿用上次资料，请提供要查的文件或条款。")
        decl = self.declaration(q, m)
        if decl:
            return decl
        explicit = "《" in q or any(k in raw for k in self.keys if len(k) >= 5)
        if explicit or TURN.search(q) or ORD.search(q) or PREV.search(q) or ANOTHER.search(q):
            return self.fallback(query, m)
        corrected = edit_prefix(q)
        rawfocus = normal(corrected)
        aliases = [k for k in m.aliases if k in rawfocus]
        if aliases:
            selected = [k for k in aliases if not any(k != v and k in v for v in aliases)]
            if len(set(m.aliases[k] for k in selected)) != 1:
                return Target("stop", reason="存在多个简称指向不同文件。")
            key = max(selected, key=len)
            p = m.aliases[key]
            if any(EXCLUDE.search(a[-5:]) for a in rawfocus.split(key)[:-1]):
                return Target("stop", reason="已排除该简称对应的文件。")
            rest = re.sub(re.escape(key) + r'[”」’"]?(?:里|那份|中|的)?', "", corrected, flags=re.I)
            rest = re.sub(
                r'^(?:切回|用|翻回|那|转到|翻|看|回|再看|换到|回到|说回|按|先看|还是)?[“「‘"]?[，,。 ]+',
                "",
                rest,
            )
            return fresh(p, m, "nickname", rest)
        if FIRST.search(q) and re.search(
            r"第[一1]问|头一份|最先|首份|最初|开始|开头|最早.{0,5}(问|提|聊|说|看|查|文件|份|本)", q
        ):
            if m.positions:
                p = min(m.positions, key=lambda f: m.positions[f][1])
                return fresh(p, m, "first", q, m.get(m.positions[p][1]))
        carry = m.trail if self.budget.pending else {}
        if DIVERT.search(q) and not EDIT.search(q) and not re.search("不是|不对|应该|其实", q):
            carry = {}
        part = re.split(r"[，。；？！,;?!]", corrected, 1)[0]
        if len(part) < 4:
            part = corrected
        cue = bool(RELATIVE.search(q) or SWITCH.search(q))
        # Disambiguate names before considering the content of an unrelated subquestion.
        clues = self.titles.extract(part)
        if (not m.head or carry) and sum(len(w) for w, t in clues if not YEAR.fullmatch(w)) < 3:
            clues = self.titles.extract(corrected)
        content = sum(len(w) for w, t in clues if not YEAR.fullmatch(w))
        relative = bool(
            m.head
            and (SWITCH.search(q) or re.search("同一|同个|还是|那[份年版]|那一[份版]|[0-9]年版", q))
        )
        title_request = bool(
            not m.head
            or carry
            or (
                relative
                and (
                    content >= 3
                    or any(YEAR.fullmatch(w) for w, t in clues)
                    or (
                        content
                        and re.search("市|区|县|省|学校|局|馆|大学|学院|版本|机构|地区|单位", q)
                    )
                )
            )
            or content >= 6
            and not QUESTION.search(part)
        )
        if title_request and clues:
            result = self.titles.resolve(clues, m, carry, relative)
            if result is not None:
                pool, size, inherited = result
                age = (carry.get("age", 0) + 1) if inherited else 1
                if len(pool) == 1 and (
                    size >= 4
                    or (size >= 3 and (inherited or cue or not m.head))
                    or (
                        relative
                        and size >= 2
                        and bool(
                            re.search("单位|年份|部门|名称|机构|换成|改问|改为|说的是|指的是", q)
                        )
                    )
                ):
                    p = next(iter(pool))
                    if inherited or not m.head or (relative and p != m.head["project"]):
                        return fresh(p, m, "alias", q)
                if len(pool) > 1 and (
                    not m.head
                    or inherited
                    or (relative and size >= 4 and not QUESTION.search(part))
                ):
                    return self.pending(m, pool, size, age)
                if not pool and not m.head and carry:
                    return self.pending(m, [], 0, age)
        if carry and not m.head:
            return self.pending(m, carry["ids"], carry.get("support", 0), carry.get("age", 0) + 1)
        if REFER.search(q) and m.positions and not MULTI.search(q) and not EXCLUDE.search(q):
            # Search *question topics*, never old answer text. Do not search the new task.
            lead = re.split(r"[。！？；,，?]", q)[0]
            cue = re.sub(
                r"^(?:现在|麻烦|我想|说回|回到|再看|还是|之前|前面|上次|先前|原来|早先|当时|开头|最初|那个|那次|回|找|我|先|看|提到|说过|讨论|聊过|问过|谈过|问|查|的|关于|我们)+",
                "",
                lead,
            )
            cue = re.split(r"的那|那[个本次部份]|这[个本部份]|的文件|时用|那一|之前", cue)[0]
            if len(cue) >= 3 and not QUESTION.search(cue):
                t = m.topic(cue)
                if t and len(terms(cue) & terms(t["focus"])) >= 2:
                    return fresh(t["project"], m, "topic", q, t)
        out = self.fallback(query, m)
        if (
            out.mode == "stop"
            and m.last_scope
            and "当前没有可靠" in out.reason
            and not (REFER.search(q) or SWITCH.search(q) or EXCLUDE.search(q))
        ):
            return Target("follow", m.last_scope, None, q)
        return out

    def choose(self, query, m):
        result = self.route(query, m)
        m.scope_decision = dict(
            mode=result.mode,
            fromPending=bool(m.trail),
            candidates=len(getattr(m, "next_trail", {}).get("ids", [])),
        )
        return result
