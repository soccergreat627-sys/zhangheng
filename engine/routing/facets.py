"Resolution by immutable identity, mutable facets, and scoped conversational references."

import re
import unicodedata
from difflib import SequenceMatcher

from engine.memory.records import normal, terms
from engine.routing.candidates import (
    DIVERT,
    GENERIC,
    MULTI,
    NAMED,
    QUESTION,
    REFER,
    YEAR,
    cancelled,
    declaration,
    edit_prefix,
    fresh,
    jurisdiction,
    route_candidates,
)
from engine.routing.references import (
    ANOTHER,
    CLEAN,
    EXCLUDE,
    FIRST,
    ORD,
    PREV,
    TURN,
    Target,
    scrub,
)

NAV = re.compile(
    "换|改|再看|切|另|回到|指的|翻|说的是|找|发的|单位|版本|查|看下|那[份本版]|年版|这家|同[一城年家]|还[按用是]|说错|应该是|其实是|不是|不对|前面|刚才|之前|原先|那部|跳到"
)

DONT = re.compile(
    r"(?:别|不(?:要|用)|暂不|先不)(?:再|去|急着)?(?:换|跳|看|切|翻|改查|转|查|打开)|先放[着下]|先别动"
)

STAY = re.compile(
    "这[个份本部家]|手上|当前|接着|继续|原[处文来先]|问完|不[变动换切]|还是|仍[然然旧是]|刚才"
)

REPLACE = re.compile(
    "改|换|说错|搞错|写错|弄错|不对|纠正|更正|应[该当]是|其实是|而是|实际是|不是|记错"
)

REV = re.compile(
    r"(?:以前|之前|前面|先前|上次|刚才|当时).{2,22}(?:之前|以前|前一)(?:的)?(?:那|这)?(?:个|一)?(?:份|本|部|个文件)"
)

EDITIONS = re.compile(
    "(?:第[〇一二三四五六七八九十0-9]+[期批卷版季次]|[春夏秋冬]季|(?:[一-鿿]{1,2})版)"
)

GEO = re.compile("(?:市|区|县|省|州|乡|镇|街道|地区|特区)$")

AGENCY = re.compile("委|局|厅|站|中心|处|机构|馆|办|协会|部门|公司|学校|院|台|所|会|部")


def level(key):
    if YEAR.fullmatch(key):
        return "year"
    if GEO.search(key):
        return "place"
    if EDITIONS.fullmatch(key):
        return "edition"
    if AGENCY.search(key):
        return "issuer"
    return "label"


def ask_more(router, m, ids, atoms, age=1):
    ids = sorted(ids)
    if ids and len(ids) <= 80 and age <= router.budget.pending:
        m.next_trail = dict(ids=ids, age=age, atoms=list(atoms)[-10:], support=sum(map(len, atoms)))
    if len(ids) > 1:
        for name, fn in [
            ("年份", lambda s: YEAR.findall(s)),
            ("地区", lambda s: jurisdiction.findall(s[:10])),
            ("版本或批次", lambda s: EDITIONS.findall(s)),
        ]:
            vals = {tuple(fn(router.names[p])) for p in ids}
            if len(vals) > 1:
                break
        else:
            name = "发文单位或完整标题"
        return Target("stop", reason=f"仍有 {len(ids)} 份资料符合线索，请补充{name}。")
    return Target("stop", reason="文件线索不足或有冲突，请补充文件名、地区或年份。")


def group(router, a):
    return {p for p, t in router.names.items() if a in t}


def sibling(router, head, candidates, atoms):
    """Require a single compatible edit of an existing title. A tie is never broken by rank."""
    key = router.names[head]
    scores = []
    for p in sorted(candidates):
        a, b = router.grams[p], router.grams[head]
        overlap = len(a & b) / max(1, len(a | b))
        if overlap < 0.17:
            continue
        title = router.names[p]
        if not any(YEAR.fullmatch(w) for w in atoms) and YEAR.findall(title) != YEAR.findall(key):
            continue
        if not any(GEO.search(w) or title.startswith(w) for w in atoms):
            first = jurisdiction.match(key)
            if first and not title.startswith(first[0]):
                continue
        # Count independent replacement regions, so moving to another agency
        # cannot also silently change the qualifier at the opposite end.
        diff = SequenceMatcher(None, key, title, autojunk=False)
        extra = sum(
            1
            for op, x, y, l, r in diff.get_opcodes()
            if op != "equal"
            and not any(w in title[max(0, l - len(w) + 1) : r + len(w) - 1] for w in atoms)
        )
        scores.append((0.5 * overlap + 0.5 * diff.ratio() - 0.23 * extra, p))
    scores.sort(reverse=True)
    if not scores or scores[0][0] < 0.47 or len(scores) > 1 and scores[0][0] - scores[1][0] < 0.095:
        return ""
    return scores[0][1]


def facets(router, q, m):
    # Current navigation span only. Do not interpret answer-bearing dates as publication years.
    carry = m.trail if router.budget.pending else {}
    if DIVERT.search(q) and not REPLACE.search(q):
        carry = {}
    parts = [a for a in re.split("[，。；？！,;?!]", q) if a][:5]
    src = []
    for a in parts:
        if DONT.search(a):
            continue
        if not src or NAV.search(a) or (not QUESTION.search(a) and len(a) < 19):
            src.append(a)
        if QUESTION.search(a) and not REPLACE.search(a):
            break
    if not src:
        return
    prefix = "，".join(src)
    edited = REPLACE.search(prefix)
    if edited:
        after = edit_prefix(prefix)
        if after != prefix and router.titles.extract(after):
            prefix = after
    clues = router.titles.extract(prefix)
    best = []
    for w, ps in clues:
        if not ps or w in GENERIC:
            continue
        if YEAR.fullmatch(w) and not (
            carry or re.search(w + "年?(?:度|版|的|那|修|发|印|出|[，,。]|$)", prefix)
        ):
            continue
        if (
            len(w) == 2
            and len(ps) > max(9, len(router.names) // 10)
            and not (GEO.search(w) or EDITIONS.fullmatch(w))
        ):
            continue
        if (
            len(w) == 2
            and not GEO.search(w)
            and not EDITIONS.fullmatch(w)
            and not AGENCY.search(w)
            and not any(router.names[p].startswith(w) for p in ps)
            and not carry
            and not NAV.search(prefix)
            and not any(len(x) > 2 and t & ps for x, t in clues)
        ):
            continue
        best.append((w, set(ps)))
    old = m.head["project"] if m.head and not m.dirty else m.last_scope
    relative = bool(
        old and (NAV.search(prefix) or re.search("同|保留|照旧|不变|年份|年版|那家", q))
    )
    if not best:
        if carry:
            return ask_more(router, m, carry["ids"], carry.get("atoms", []), carry["age"] + 1)
        return
    atoms = []
    pool = set(router.names)
    for w, ps in sorted(best, key=lambda x: (-len(x[0]), len(x[1]))):
        if pool & ps:
            pool &= ps
            atoms.append(w)
        elif YEAR.fullmatch(w) or GEO.search(w) or len(w) >= 4:
            if carry or relative and not QUESTION.search(prefix):
                return ask_more(router, m, [], [])
            return
    explicit = sum(len(w) for w in atoms if not YEAR.fullmatch(w))
    dist = any(level(w) != "label" for w in atoms)
    if carry:
        prev = set(carry["ids"])
        if pool & prev:
            pool &= prev
            atoms += carry.get("atoms", [])
        elif edited:
            # Replay compatible positive facets. Replace an old year/edition,
            # do not resurrect arbitrary supersets on a plain contradiction.
            for w in carry.get("atoms", []):
                other = group(router, w)
                if pool & other:
                    pool &= other
                    atoms.append(w)
        elif explicit < 5:
            return ask_more(router, m, [], [])
        if len(pool) == 1 and sum(map(len, atoms)) >= 4:
            return fresh(next(iter(pool)), m, "alias", q)
        return ask_more(router, m, pool, atoms, carry["age"] + 1)
    if old and old in pool and not re.search("另|重新找|再找|切换|换一|换个", q):
        return
    if old and relative and old not in pool:
        new = sibling(router, old, pool, atoms)
        if new and (dist or explicit >= 3 or re.search("版|期|季|地区|机构|单位", prefix)):
            return fresh(new, m, "alias", q)
    if (
        old
        and QUESTION.search(prefix)
        and not any(
            YEAR.fullmatch(w) or GEO.search(w) or router.names[p].startswith(w)
            for w, ps in best
            for p in ps
        )
        and not re.search("翻|那份|那本|版|那部|这本|切换|换到|文件", prefix)
    ):
        return
    if old and not (
        relative and (dist or explicit >= 4) or explicit >= 6 and not QUESTION.search(prefix)
    ):
        return
    if len(pool) == 1 and (
        explicit >= 5 or explicit >= 3 and (dist or len(atoms) > 1 or not m.head)
    ):
        return fresh(next(iter(pool)), m, "alias", q)
    if len(pool) > 1 and (
        not old
        or dist
        and not QUESTION.search(prefix)
        or explicit >= 5
        and not QUESTION.search(prefix)
    ):
        return ask_more(router, m, pool, atoms)
    if (
        old
        and relative
        and dist
        and not QUESTION.search(q)
        and re.search("年份|版本|年版|换[成到]|改[为用看]|单位|发文|地区", prefix)
    ):
        return ask_more(router, m, [], [])


def resolve_facets(router, query, m):
    q = scrub(unicodedata.normalize("NFKC", query))
    if q.count("《") == 1 and q.count("》") == 1 and not EXCLUDE.search(q):
        # A conversational name is a user assertion only with an explicit
        # naming act, a known title and exactly one quoted identifier.
        end = q.index("》") + 1
        mark = re.match(
            r'[^。！？?；“「‘《]{0,25}?(?:叫|称|喊|记|唤|命名|标|简写|缩写|用|代称)(?:它|这[本份部])?(?:作|为|成|是|做|叫|个名字)?\s*[“「‘"]([一-鿿a-zA-Z0-9_-]{2,12})[”」’"]',
            q[end:],
        )
        if mark and not re.search("什么|是否|为何|怎么|叫做什么|意思|代表|定义|哪[种些]", mark[0]):
            t = declaration(
                router,
                q[:end] + "简称为“" + mark[1] + "”。" + q[end + mark.end() :].lstrip("，。；,: "),
                m,
            )
            if t:
                return t
    if not q or q in CLEAN or "《" in q or TURN.search(q) or ORD.search(q) or cancelled(q):
        return route_candidates(router, query, m)
    if DONT.search(q) and STAY.search(q) and m.head and not m.dirty:
        rest = "，".join(a for a in re.split("[，。,；;]", q) if not DONT.search(a))
        return Target("follow", m.head["project"], m.head, rest or q)
    if (PREV.search(q) or REV.search(q)) and not MULTI.search(q):
        k = 2 if "上上" in q else 1
        if len(m.positions) > k:
            return fresh(list(m.positions)[k], m, "previous", q)
        return Target("stop", reason="无法确定更早的文件。")
    key = normal(q)
    if (
        any(k in key for k in m.aliases)
        or FIRST.search(q)
        or ANOTHER.search(q)
        or NAMED.search(q)
        or re.search("简称|以后.{0,7}叫|记作|叫它|代号|改叫|就叫", q)
        or any(k in key for k in router.keys if len(k) >= 5)
    ):
        return route_candidates(router, query, m)
    # Explicit reference to a previously discussed topic searches the conversation
    # first. Its content is not a fresh title query over the entire library.
    if m.positions and REFER.search(q) and not (MULTI.search(q) or EXCLUDE.search(q)):
        lead = re.split("[。！？；,，?]", q)[0]
        pointer = re.search(
            "之前|早先|以前|上次|刚才|当时|前面|提到|谈过|问过|讨论|聊过|说过", lead
        )
        if pointer and len(lead) >= 6:
            terms0 = re.sub(
                "之前|早先|以前|上次|刚才|当时|前面|提到|谈过|问过|讨论|聊过|说过|那一?[份本部]|回到|说回|那次",
                "",
                lead,
            )
            if len(terms0) >= 3:
                ref = m.topic(terms0)
                if ref and len(terms(terms0) & terms(ref["focus"])) >= 2:
                    return fresh(ref["project"], m, "topic", q, ref)
    if (
        m.head
        and not m.dirty
        and not m.trail
        and QUESTION.search(q)
        and not (
            re.search(
                "再找|看看|找一下|查查|改查|回到|切[去到换回]|换[个份本到成看回]|改[查看用]|跳|翻|那[本份部]|另[一份]|上次|文件|说回|早先|之前|前面|回看|再看|再查|当时|版|指的|同[一年家]|发文",
                q,
            )
            or re.search("市|县|省|地区|单位", q[:10])
            and NAV.search(q)
        )
    ):
        return Target("follow", m.head["project"], m.head, q)
    t = facets(router, q, m)
    if t:
        return t
    out = route_candidates(router, query, m)
    if not out.project:
        return out
    if m.dirty and out.mode == "follow" and not m.last_scope:
        return Target("stop", reason="上一轮未确认范围，请先补充文件线索。")
    if (
        m.head
        and not m.dirty
        and out.mode == "alias"
        and out.project != m.head["project"]
        and not NAV.search(q)
    ):
        return Target("follow", m.head["project"], m.head, q)
    return out
