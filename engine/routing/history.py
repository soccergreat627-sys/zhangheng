"Separate file identity from edits to a document's rows, dates and predicates."

import re

from engine.memory.records import normal, unpack
from engine.routing.candidates import fresh
from engine.routing.declarations import explicit, marker
from engine.routing.facets import DONT, STAY
from engine.routing.references import CLEAN, ORD, PREV, TURN, Target, number
from engine.routing.selection import COMPARE, select_using_evidence
from zhangheng.search import risky

GRID = re.compile(
    r"表格|[图原本附上那该同张查从按列在对种页大览]表|表[一二三四五六七八九十\d中头里上内格下的]|指标|基[期数准]|栏|单元格|横[排向]|竖[排向]|[这那同换错前后几两三各一二四五\d]行|[这那同换错前后几两三各一二四五\d]列|现值|属性|目标值|完成值|列名|行名|[12]\d{3}年.{0,14}[12]\d{3}年"
)

EDIT = re.compile(
    r"改|换|说错|纠正|有误|错了|更正|不是|不看|别[用算看]|不[用要问算]|而是|口径|看成|说反|搞反|混[淆了]|重新|重来|漏了|应[该为]|其实|只[要看问]|才对"
)

DOC = re.compile(
    r"版本|发文|文号|发布|印发|年版|单位换成|地区|同城|同年|换[一本个部份]文|换[本部份]|另[一份本]|那[部份本]|切到|切回|换到|换回|改查|回到|找回|文件|资料|文档|题名|标题|旧版|上次|先前|之前那|刚才那|[哪几两]份"
)

STICK = re.compile(
    "接着|继续|同一|这[张个段份本页行列项栏些]|刚才|还是|刚刚|剩下|上[一轮次]|不变|别动|原来|沿用|照旧|同样|另外|这里|它|那[行列项栏]|上面|再问|以下|其中|这次|前面|其余|顺序"
)

UNKNOWN = re.compile(
    "不确定|没记|没说|不知道|搞不清|分不清|只记得|辨不|认不|看不清|不清楚|没写|忘了|仅凭|光凭|无法确定|没看清|没抄|缺了|拿不准|记不清|没给|只知|没标|猜得|能确定|能判断|能定位"
)

NO_NAME = re.compile(
    r"地名|地区|市名|县名|区名|省名|名字|标题|名称|题名|文件|资料|[两几哪多]份|哪[个一]?[本市县区部]|这[一张页份]|版本|文号|城市|地方|辨得|截图|看得见|只剩"
)


def recall(m, n):
    if not m.floor < n < m.turn:
        return
    with m.j.db() as db:
        r = db.execute(
            "SELECT body FROM events WHERE rev=? AND sid=? AND epoch=? AND n=?", (*m.key, n)
        ).fetchone()
    if not r:
        return
    a = unpack(r[0])
    c = a.get("context") or {}
    if len(a["projects"]) != 1 or c.get("project") != a["projects"][0]:
        return
    if a["status"] != "answered" and not (c.get("scope_decision") or {}).get("anchored"):
        return
    # A failed extraction may retain a user request, never its factual payload.
    return dict(
        project=c["project"],
        question=a["question"],
        substantive=bool(a.get("model_calls") and a["status"] == "answered"),
        turn=n,
        grid=c.get("table_focus") if a["status"] == "answered" else None,
        anchored=(c.get("scope_decision") or {}).get("anchored", False),
    )


def affirmative(q):
    # Ignore superseded clauses only in explicit substitution constructions.
    parts = re.split(r"[。，,；;！？?]", q)
    clean = []
    for i, z in enumerate(parts):
        if i + 1 < len(parts) and re.search(
            "^(不是|不看|不要|不问|先不|别再|刚才.*错|我.*[错混])", z
        ):
            continue
        z = re.sub(
            "^.*?(?:而是|改[成用为查读问看]|换[为成]|更正[为成]?|应该是|实际是|指的是|要的是|说的是)",
            "",
            z,
        )
        if z:
            clean.append(z)
    return "，".join(clean) or q


def prior_predicate(m, project, budget):
    """An overview or a page turn may interrupt a task, but is not itself a task.

    Only borrow an earlier user predicate across consecutive successful reads in
    the same file. Never reuse a proposed answer, or cross a switch or reset.
    """
    for n in range(m.turn - 1, max(m.floor, m.turn - budget.recent - 1), -1):
        frame = m.get(n)
        if not frame or frame["project"] != project:
            return None
        item = recall(m, n)
        if item and item["substantive"]:
            return item
    return None


def trusted_history(m, p):
    if not p:
        return
    n = m.turn - 1
    if getattr(m, "selected", None) and m.selected["project"] == p and m.selected.get("turn") != n:
        if (m.scope_decision or {}).get("mode") in ("number", "first", "previous", "topic"):
            n = m.selected["turn"]
    ref = recall(m, n)
    if ref and ref["project"] == p:
        return ref
    if p in m.positions:
        return recall(m, m.positions[p][0])


def resolve_from_history(router, q, m):
    if getattr(router, "plain", False):
        return select_using_evidence(router, q, m)
    if not q or q in CLEAN or re.search("清空上下文|重置会话|清除记忆|忘掉上下文", q):
        return select_using_evidence(router, q, m)
    mark = marker(q)
    if mark or "《" in q or explicit(router, q) or DONT.search(q) or COMPARE.search(q):
        return select_using_evidence(router, q, m)
    old = m.last_scope if m.dirty else (m.head or {}).get("project")
    if not old and m.turn > m.floor + 1 and not m.trail and STICK.search(q):
        last = recall(m, m.turn - 1)
        if last:
            old = last["project"]
    # A named positive destination supersedes a negated alias or reported mistake.
    present = {k: p for k, p in m.aliases.items() if k in normal(q)}
    if present:
        key = normal(affirmative(q))
        keys = [
            k
            for k in present
            if k in key and not any(k != v and k in v and v in key for v in present)
        ]
        targets = {present[k] for k in keys}
        if len(targets) == 1 and (
            len(present) > 1
            or re.search("转[回到]|切[回到]|回到|用|换[成回到]|改成|说回|翻回|查|看", q)
        ):
            k = max(keys, key=len)
            if not re.search(
                "不要|不查|别用|不看|不用|不是|排除|别看", normal(q).split(k)[-2][-4:]
            ):
                if not TURN.search(q) or len(present) > 1:
                    return fresh(present[k], m, "nickname", q), "label-change"
        return select_using_evidence(router, q, m)
    if TURN.search(q):
        orig = select_using_evidence(router, q, m)
        if orig[0].project:
            return orig
        if len(TURN.findall(q)) == 1 and not re.search("排除|不要回|不[用看查]第", q):
            event = recall(m, number(TURN.search(q)[1]))
            if event and event["anchored"]:
                return Target("number", event["project"], None, q), "pointer"
        return orig
    if (
        UNKNOWN.search(q)
        and NO_NAME.search(q)
        and not (STAY.search(q) and not re.search("哪份|不确定|搞不清|分不清|不知道", q))
    ):
        return Target(
            "stop", reason="这些线索不足以确认文件，请补充地区、标题或版本。"
        ), "uncertain"
    if PREV.search(q) or ORD.search(q):
        return select_using_evidence(router, q, m)
    if old and not m.trail and not risky(q):
        table = bool(GRID.search(q))
        subject = bool(EDIT.search(q) or STICK.search(q))
        navigation = DOC.search(q)
        if (
            navigation
            and table
            and not re.search(
                "版本|年版|发文|文件|文档|资料|另一|切[回到]|那[份本部]|[上下]一份|同城|机构|地区",
                q,
            )
        ):
            navigation = None
        # Protect the current document against accidental title matches in a metric edit.
        if (table or subject) and not navigation:
            head = re.split("[。；;！？?]", q)[0]
            title, _ = router.search.lookup(head)
            if (
                not title
                or title == old
                or not re.search(
                    r"(?:省|县|区|市|局|条例|[规计]划|通知|办法|意见稿|预案|细则|指南)", head
                )
            ):
                prior = m.latest(old) if not m.dirty else None
                if (table or EDIT.search(q)) and prior and len(q) > 12:
                    prior = dict(
                        prior,
                        anchors=[],
                        article="",
                        articles=[],
                        question_facets=[],
                        slots={},
                        focus="",
                    )
                return Target("follow", old, prior, q), "metric" if table else "current"
    return select_using_evidence(router, q, m)
