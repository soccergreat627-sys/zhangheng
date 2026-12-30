"User-declared identity is a different signal from a successful answer.\nAll fallbacks observe the current revision, session and clear boundary."

import re

from engine.memory.conditions import ASK, REPAIR
from engine.memory.records import normal, terms, unpack
from engine.routing.references import TURN, number
from zhangheng.search import risky

CUT = re.compile("不是|别再|不问|不查|别看|不看|别用|不要|取消|撤回")


def declaration(m, n):
    if n <= m.floor or n >= m.turn:
        return None
    with m.j.db() as db:
        r = db.execute(
            "SELECT body FROM events WHERE rev=? AND sid=? AND epoch=? AND n=?", (*m.key, n)
        ).fetchone()
    if not r:
        return None
    prev = unpack(r[0])
    if len(prev["projects"]) != 1:
        return None
    p = prev["projects"][0]
    q = prev["question"]
    trace = prev["context"].get("scope_decision") or {}
    titles = re.findall("《([^》]+)》", q)
    explicit = len(titles) == 1 and normal(titles[0]) == normal(p)
    if not explicit and not (
        trace.get("anchored") and trace.get("mode") in ("number", "nickname", "explicit", "named")
    ):
        return None
    if CUT.search(q) and not explicit:
        return None
    return p


def topic(m, q):
    if not m.positions:
        return None
    before = re.split("[。！？；，,?]", q)[0]
    if not re.search(
        "以前|上次|之前|前面|曾经|回到|找回|聊过|提过|讨论|那本|那份|当时|早先|回去|翻回|谈到|原先|说过|看的|上次",
        before,
    ):
        return
    part = re.sub(
        "以前|上次|当时|原先|先前|早先|回到|前面|之前|刚才|我[们]?|的那|那一?[份本部]|当时|问过|记得|提到|谈到|讨论过?|提过|说过|聊过|查过|文件|资料",
        "",
        before,
    )
    if len(part) < 3:
        return
    hit = m.topic(part)
    if not hit:
        return
    common = terms(part) & terms(hit["focus"])
    if sum(len(x) - 1 for x in common if not x.isdigit()) < 4:
        return
    return hit


def logical_question(q):
    """Drop only abandoned branches that have another affirmative requested target."""
    parts = [x for x in re.split("[,，；;。！？?]", q) if x]
    if not any(ASK.search(x) and not CUT.search(x) for x in parts):
        return q
    kept = [
        x
        for x in parts
        if not re.match("^(?:不再问|不问|先不管|别再列|不要列|不用列|别再查|先不看)", x)
    ]
    return "，".join(kept) if kept and len(kept) != len(parts) else q


def revise(patch, state, rt):
    if patch.get("status") or "effective" not in patch:
        return patch
    c = patch["context"]
    text = patch["effective"]
    q = state["question"]
    m = rt.context.store.journal.view
    if c.get("recall", {}).get("route") == "number" and not getattr(m, "selected", None):
        ptr = TURN.search(q)
        if ptr:
            c["based_on"] = c["recall"]["ref"] = number(ptr[1])
            rt.context.task.log("文件回指", "按用户明确指定的文件恢复范围，未恢复旧答案或条文。")
    if c.get("is_correction") or REPAIR.search(q):
        text = logical_question(text)
        if c.get("inherited_facets") and re.search(
            "只改|单改|只问|只要|只看|仅问|仅要|单独|最后[一那]|第[一二三四五1-5]项", q
        ):
            prefix = text.partition("，按顺序核对")[0]
            if len(prefix) > 5 and ASK.search(prefix):
                text = prefix
                c.update(question_facets=[], inherited_facets=False)
                c["recall"]["historyChars"] = 0
        if text and not risky(text) and text != patch["effective"]:
            patch.update(effective=text, topics=[text])
            c.update(focus=text, subject="", anchors=[])
    return patch
