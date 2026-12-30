"Resolve changes of jurisdiction/edition in a title family, never by the date of a claim."

import re

from engine.memory.records import normal, terms
from engine.routing.references import CLEAN, EXCLUDE, ORD, PREV, TURN, Target, revised

YEAR = re.compile(r"(?:19|20)\d{2}")

AREA = re.compile(r"^([\u4e00-\u9fff]{2,7}?(?:省|市|县|区|州|特别行政区))")

VERSION = re.compile(r"征求意见稿|修订草案|草案|修订版|试行|暂行|实施版|正式版")

SHIFT = re.compile("换|改|切|调回|回到|看|用|按|查|翻|转到|要问|问的是|说的是|指的是|对比|还是")

NOUN = re.compile(
    r"版|那[一]?份|那部|那[一]?年(?:的文件|那份)|的(?:通知|规定|文件|办法|材料|通告)|新稿|旧稿"
)


def parts(title):
    s = normal(title)
    a = AREA.search(s)
    return (
        a[1] if a else "",
        set(YEAR.findall(s)),
        set(VERSION.findall(s)),
        terms(VERSION.sub("", AREA.sub("", YEAR.sub("", s).replace("年度", "").replace("年", "")))),
    )


class Editions:
    def __init__(self, names):
        self.table = {p: parts(s) for p, s in names.items()}
        self.areas = {}
        for area, _, _, _ in self.table.values():
            if area:
                for key in (area, area[:-1]):
                    self.areas.setdefault(key, set()).add(area)

    def redirect(self, q, m):
        if (
            not m.head
            or "《" in q
            or q in CLEAN
            or TURN.search(q)
            or ORD.search(q)
            or PREV.search(q)
        ):
            return
        if any(k in normal(q) for k in getattr(m, "aliases", {})):
            return
        clause = re.split("[，,。；;？！?]", revised(q))[0]
        if not (SHIFT.search(clause) or NOUN.search(clause)) or EXCLUDE.search(clause):
            return
        # A date inside an actual eligibility test is not a request to switch editions.
        if re.search(
            r"\d年(?:以前|之前|以后|之后|以来|起|底|满|内|度?的?(?:申请|毕业|参[保加]|出生|登记|入职|收入|领|买|办理)|\d)",
            clause,
        ):
            return
        keys = [
            k
            for k in self.areas
            if k in clause
            and (
                k[-1] in "市县区省州"
                or NOUN.search(clause)
                or re.search(
                    "(?:换成|改为|换到|切到|回到|改问)" + re.escape(k) + "(?:的|呢|$)", clause
                )
            )
        ]
        geo = self.areas[max(keys, key=len)] if keys else set()
        years = (
            set(YEAR.findall(clause))
            if NOUN.search(clause)
            or re.search(r"(?:改用|切到|换成|换到|改为|回到)\s*\d{4}年?(?:的|那|呢|$)", clause)
            else set()
        )
        variants = set(VERSION.findall(clause))
        if not (years or geo or variants) or len(years) > 1:
            return
        original = m.head["project"]
        if original not in self.table:
            return
        region, dates, modes, base = self.table[original]
        if len(base) < 3:
            return
        if not (
            (geo and region and region not in geo)
            or (dates and years and not years <= dates)
            or (variants and not variants <= modes)
        ):
            return
        # Keep unmodified attributes. Reject a substitute from an unrelated policy family.
        scores = []
        for p, (area, ys, vs, title) in self.table.items():
            if (
                geo
                and area not in geo
                or years
                and not years <= ys
                or variants
                and not variants <= vs
            ):
                continue
            if not geo and region and area != region:
                continue
            if not years and dates and ys and not dates & ys:
                continue
            sim = len(base & title) / max(1, len(base | title))
            if sim >= 0.55:
                scores.append((sim + (0.1 if modes == vs and not variants else 0), p))
        if scores:
            scores.sort(reverse=True)
            if len(scores) > 1 and scores[0][0] - scores[1][0] < 0.1:
                return Target("stop", reason="存在多个相近版本，请说明完整文件名。")
            p = scores[0][1]
            return Target("alias", p, m.latest(p), revised(q))
        if (
            len(clause) < 22
            and NOUN.search(clause)
            and not re.search(r"哪|什么|如何|多久|多少|是否|几", clause)
        ):
            return Target("stop", reason="没有唯一匹配该地区或年份的同类文件，请说明完整文件名。")
