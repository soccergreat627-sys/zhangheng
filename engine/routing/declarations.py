"Separate a user's file declaration from retrieval about the file's contents."

import re

from engine.memory.records import normal
from engine.routing.candidates import fresh
from engine.routing.continuity import check_label
from engine.routing.facets import facets, resolve_facets
from engine.routing.references import TURN, Target, scrub

QUOTED = re.compile(r'[“「‘『"]([一-鿿0-9A-Za-z_-]{2,12})[”」’』"]')

REGISTER = re.compile(
    r"(?:记|称|标|喊|叫|定名|命名|简写|缩写|代号|短名|名字|取名|代称|简称|唤|命名|备注|贴|起名|别名|编号|简称为|以后.{0,6}说)(?:它|这[本部份]|其|一下)?(?:为|是|成|作|做|叫|就好)?[：:\s]*$"
)

DENY = re.compile("不要|不用|不是|先别|别再|不再|不指|并非|别用|不看|不问|不叫|不要叫")

PRONOUN = re.compile(r"这[册份本部篇稿]|该[项份本部文篇稿]|它|手上|眼前|当前|刚才|本[文稿]")

BACK = re.compile(
    r"上次|回去|前面|上面|早先|之前|提到|说过|问过|最初|谈到|聊过|当时|讨论|先前|原先|最开始|回到|那次|翻回"
)

MOVE = re.compile(
    "文件|翻到|换[一本个份成到]|调出|转[到回]|翻[到回]|切[到回换]|回到|资料|材料|版[本次]|年份|另[一本份个外]|发文|[那这]一?[本部份册]|[0-9]年[版修发印]|同[一城年]|还[按是]|前面|说回|再看|跳到|地区|公告|文号"
)

UNCERTAIN = re.compile(
    "忘[记了]|没看清|看不清|不确定|不知道|记不清|只记|分不清|没写|没说|搞不清|好几|[两几多]份|不清楚|还没[找问拿]|不记得|不太确定|只剩|才知道|记混了|半截|不完整"
)

CONTENT = re.compile(
    "条款|条文|表格|本[条款页章]|[这那一]段|这[个项页块节栏行]|这一|那一[段行页]|附件|第.{1,4}[条章节]|其中|前者|后者|里面|文中|改[问写成]|[上下]一[条项]|这版|那一栏|刚才|这个|同样|接着|继续|这个|换[一个]条件"
)


def marker(q):
    clean = re.sub("《[^》]*》", lambda m: " " * len(m[0]), q)
    hits = []
    for m in QUOTED.finditer(clean):
        prefix = clean[: m.start()].rstrip()
        if REGISTER.search(prefix) and not re.search(
            "为什么|能否|意思|如何|怎么|是否|什么|何谓|不叫|不是|定义", prefix[-15:]
        ):
            hits.append(m)
    return hits[0] if len(hits) == 1 else None


def usable(name, aliases, exact, project):
    try:
        k = check_label(name)
    except ValueError:
        return False
    return k not in exact and aliases.get(k, project) == project


def explicit(router, q):
    raw = normal(q)
    matches = [k for k in router.keys if len(k) >= 6 and k in raw]
    maximal = [k for k in matches if not any(k != v and k in v for v in matches)]
    if len(maximal) != 1:
        return ""
    ids = router.exact[maximal[0]]
    if len(ids) != 1:
        return ""
    if "《" in q and any(normal(t) not in router.exact for t in re.findall("《([^》]+)》", q)):
        return ""
    return next(iter(ids))


def bind_name(router, q, m, mark):
    lead = q[: mark.start()]
    name = mark[1]
    p = explicit(router, lead)
    if DENY.search(lead):
        return Target("stop", reason="被排除的文件不能用于登记简称。")
    if not p and "《" not in lead:
        if TURN.search(lead):
            p = resolve_facets(router, lead, m).project
        elif m.trail:
            guess = facets(router, lead, m)
            if guess:
                p = guess.project
        elif (PRONOUN.search(lead) or len(lead) <= 6) and m.head and not m.dirty:
            p = m.head["project"]
            verified = router.titles.extract(lead)
            if any(len(w) >= 3 and ps and p not in ps for w, ps in verified):
                p = ""
        elif m.last_scope and PRONOUN.search(lead):
            p = m.last_scope
        elif not m.head or MOVE.search(lead):
            guess = facets(router, lead, m)
            if guess:
                p = guess.project
    if not p:
        return Target("stop", reason="需要先确定资料范围，尚未登记该名称。")
    if not usable(name, m.aliases, router.exact, p):
        return Target("stop", reason="该简称已占用或不适合登记。")
    tail = scrub(q[mark.end() :])
    if "《" in tail or TURN.search(tail):
        return Target("stop", reason="登记后不能同时跳转另一份资料。")
    m.label = p, name
    if not tail:
        m.label_only = True
        return Target("stop", reason="已登记本会话简称“" + name + "”。")
    return fresh(p, m, "nickname", tail)
