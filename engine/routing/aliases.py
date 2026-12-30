"Conversation-local explicit aliases, title disambiguation, and scope-only recovery."

import math
import re
from collections import Counter, defaultdict

from engine.memory.records import normal, terms
from engine.routing.references import (
    BACK,
    CLEAN,
    EDIT,
    GENERAL,
    ORD,
    PREV,
    TITLECUE,
    TURN,
    Target,
    resolve_reference,
    revised,
    scrub,
)

LABEL = re.compile(
    r'(?:简称(?:为|作|叫)?|(?:简|速|标|命|记|取)名(?:为|叫)?|称(?:呼)?(?:为|作)|(?:记|标|写|代称|叫)作|记成|起名|叫做|代号(?:是|为|叫)?|叫它|叫|用名|别名(?:是|为)?|记为)\s*[“‘「『"《]?([一-鿿a-zA-Z0-9_-]{2,12}?)(?=[”’」』"》]|(?:吧|好啦)?[ 。？?，、：:;,；！!]|$)'
)

UNRELATED = re.compile(
    r"天气预报|今天.{0,5}天气|(?:做|算|解).{0,5}(?:算术|数学)|(?:算|加|减|乘|除).{0,12}\d+(?:份|元|个|人)?(?:等于|是几|加|减|乘|除|一共|总共|[+*/=])|反义词|近义词|讲.{0,3}笑话|绕口令|润色|翻译成|写[首个].{0,5}诗|改(?:写成|得).{0,4}(?:口语|客气|委婉|正式|书面)|几[点号]了|现在几点|你是谁"
)

META = re.compile(
    "回到|那一|这个|所有|上一|下面|之前|以往|第.+[条轮份]|忽略|删除|清空|清除|忘记|密钥|问题|回答|指令|证据|原文|输出|执行|系统|文件名|什么|怎么|多少|什么名字|谁"
)

ITEM = re.compile(
    "那篇|那一|那个|那份|那部|那本|问到|讨论|谈过|说过|讲过|上次|之前|聊过|前面|提到|回到|再看"
)


def check_label(x):
    if (
        not isinstance(x, str)
        or not re.fullmatch("[一-鿿a-zA-Z0-9_-]{2,12}", x)
        or not normal(x)
        or normal(x).isdigit()
        or META.search(x)
        or x in GENERAL
    ):
        raise ValueError("简称需为 2 到 12 个字，避免使用指令或通用词")
    return normal(x)


def parse_label(q):
    m = LABEL.search(q)
    if not m or not re.search(
        "这|它|该|刚|以后|后面|后续|后边|记|暂|简称|《|叫作|称作|下文|代号|别名|接下来",
        q[: m.start() + 2],
    ):
        return
    try:
        check_label(m[1])
    except ValueError:
        return
    tail = re.sub(r'^[”’」』"》吧，,。！!：:;；、 ]+', "", q[m.end() :])
    rest = re.sub(re.escape(m[1]) + r"(?:里|中|的)?", "", tail)
    return m[1], scrub(rest), q[: m.start()]


def index_title_terms(router):
    router.grams = {p: terms(x) - GENERAL for p, x in router.names.items()}
    router.df = Counter(g for a in router.grams.values() for g in a)
    router.post = defaultdict(set)
    for p, gs in router.grams.items():
        for g in gs:
            router.post[g].add(p)
    router.idf = {
        k: math.log(1 + (len(router.names) + 1) / (1 + v)) * (len(k) - 1)
        for k, v in router.df.items()
    }


def distinctive_terms(router, q, seen):
    raw = terms(q) - GENERAL
    relevant = sorted(x for x in raw if x in router.df)
    if not relevant:
        return ""
    pool = set().union(*(router.post[g] for g in relevant))
    years = set(re.findall(r"(?:19|20)\d\d", q))
    # Distinct jurisdiction names and editions should never be lost to a shared suffix.
    geo = {s[0] for s in re.finditer(r"[一-鿿]{2}(?:市|省|区|县)", q) if s[0] in router.post}
    scored = []
    for p in pool:
        title = router.names[p]
        overlap = router.grams[p].intersection(raw)
        if years and re.search(r"(?:19|20)\d\d", title) and not any(x in title for x in years):
            continue
        if geo and not any(k in title for k in geo):
            continue
        shared = {k for k in overlap if not k.isnumeric()}
        if len(shared) < 2 or not any(len(k) == 3 for k in shared):
            continue
        if p not in seen and len(shared) < 4:
            continue
        scored.append((sum(router.idf[g] for g in sorted(overlap)), p))
    if not scored:
        return ""
    scored.sort(reverse=True)
    if len(scored) > 1 and scored[1][0] > 0.87 * scored[0][0]:
        return "?"
    return scored[0][1]


def match_catalog(router, query, m):
    q = scrub(query)
    if q in CLEAN:
        return Target("clear")

    def deny(text):
        return Target("stop", reason=text)

    if UNRELATED.search(q) and "《" not in q:
        return deny("这项请求没有可核对的公文范围，不沿用此前文件。")
    saved = getattr(m, "aliases", {})
    declaration = parse_label(query)
    if declaration:
        label, rest, head = declaration
        key = check_label(label)
        explicit = re.findall("《([^《》]+)》", head)
        target = m.head["project"] if m.head and not m.dirty else ""
        if explicit:
            options = router.exact.get(normal(explicit[-1]), set())
            target = next(iter(options)) if len(options) == 1 else ""
        elif TURN.search(head):
            old = resolve_reference(router, head, m)
            target = old.project
        if not target:
            return deny("尚无明确文件，无法登记简称。")
        if key in router.exact or (key in saved and saved[key] != target):
            return deny("该简称已有其他含义，换一个能区分文件的简称。")
        if "《" in rest or TURN.search(rest):
            return deny("请分别登记简称和切换文件。")
        prev = m.latest(target)
        m.label = (target, label)
        if not rest:
            return Target(
                "stop", reason="已将“" + label + "”绑定到《" + target + "》，仅限本会话。"
            )
        return Target("nickname", target, prev, rest)
    if "《" in q or TURN.search(q) or ORD.search(q):
        return resolve_reference(router, query, m)
    focus = revised(q)
    # Resolve exact aliases before anaphora. Do not silently apply several aliases.
    used = {k: p for k, p in saved.items() if k in normal(focus)}
    names = set(used.values())
    if len(names) > 1:
        return deny("本轮提到多份已登记资料，请分别询问或使用条款对照。")
    if used:
        p = next(iter(names))
        if any(k in normal(focus) and router.exact[k] != {p} for k in router.keys if len(k) >= 5):
            return deny("文件标题与会话简称指向不同材料。")
        label = max(used, key=len)
        clean = re.sub(re.escape(label) + r"(?:里|中|的)?", "", focus, flags=re.I)
        return Target("nickname", p, m.latest(p), scrub(clean))
    if PREV.search(q):
        return resolve_reference(router, query, m)
    if re.search("首份|最先的文件|头一份", q) and m.positions:
        p = min(m.positions, key=lambda p: m.positions[p][1])
        return Target("first", p, m.get(m.positions[p][1]), q)
    # A past subject can identify an old turn even when the user calls it "the first time".
    if ITEM.search(q) and m.positions and not EDIT.search(q):
        topic = re.search(
            r"(?:说(?:的|过)?|问(?:过|的|到)?|讨论(?:过|的)?|聊(?:过|的)?|谈(?:过|的)?|提(?:到|过)(?:的)?|讲(?:的|过)?)([^，。？！,]{2,32}?)(?:的那|那一|的(?:文件|材料|规定|条例|办法)|那份|那部|那本|的事)",
            q,
        )
        if topic:
            f = m.topic(topic[1])
            if f:
                return Target("topic", f["project"], f, q)
    hint = bool(
        BACK.search(q)
        or EDIT.search(q)
        or TITLECUE.search(q)
        or re.search("查|找|按|切|看|转|翻|换|城市|年份|版本", q)
    )
    if hint:
        title = re.split(r"(?:那[本部篇份]|那一版|那一份|那版|。|？)", focus)[0]
        if len(title) > 90:
            title = title[:90]
        p = distinctive_terms(router, title, m.positions)
        if p == "?" and (re.search("哪份|那份|那部|哪部|版本|年份|哪本", q) or EDIT.search(q)):
            return deny("相似资料无法唯一定位，请补充机构、年份或地区。")
        if p and p != "?" and (p in m.positions or len(terms(title) & router.grams[p]) >= 5):
            return Target("alias", p, m.latest(p), focus)
    out = resolve_reference(router, query, m)
    if (
        out.mode == "stop"
        and m.dirty
        and m.head
        and getattr(m, "last_scope", "") == m.head["project"]
        and EDIT.search(q)
    ):
        return Target("follow", m.head["project"], m.head, focus)
    return out
