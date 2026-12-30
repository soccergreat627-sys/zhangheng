"Views over immutable DOCX coordinates. Neither a grid nor an address crosses a source."

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

from engine.memory.records import normal, terms
from engine.routing.history import EDIT, GRID, STICK, affirmative
from zhangheng.search import risky

DATE = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")

ROLE = [
    ("property", "属性|性质|约束性|预期性"),
    ("base", "基[期准数]|现[状值]|起点|起始|初始|基础值|当前值"),
    ("target", "目标|规划值|预期值|期末|终值|末期"),
    ("actual", "实际|完成|实现值|实绩|实有"),
    ("gain", "增长|增幅|增速|变化|增量|增减|年均"),
    ("unit", "单位"),
    ("sum", "累计|合计"),
]

IDENT = re.compile(r"(?:专栏|表格?|附表|栏)\s*第?([0-9一二三四五六七八九十]+(?:[.．-]\d+)?)")

KEEP = re.compile(
    r"照[着旧前]|如前|沿用|同样|不[变动换]|仍按|还是|这[几两三四五\d]|刚才|原先|原(顺序|样|表)|上[一轮]|\S+呢[？?]?$"
)

LIM = re.compile("仅|只查|只要|改问|单看|单独|只看|就看")

BIG = re.compile(
    "是否|有没有|能否|可否|为什么|算[一出]|相差|总和|多[出少]了|增长了多少|比较|分别[由按]谁|时间要求"
)


def uniq(items):
    return list(dict.fromkeys(items))


def roles(q):
    return {role for role, pat in ROLE if re.search(pat, q)}


def normal_num(t):
    return unicodedata.normalize("NFKC", t).strip()


def keytext(s):
    return re.sub(r"[（(][^()（）]{1,22}[）)]", "", s)


def usable(t):
    return t and len(t) <= 90 and not risky(t) and "\n" not in t and "　→　" not in t


@dataclass(frozen=True)
class Row:
    source: str
    table: int
    row: int
    caption: str
    label: str
    unit: str
    cells: tuple  # column, composite header, immutable id

    @property
    def key(self):
        return (self.source, self.table)


def make_rows(idx, p):
    local = idx.context_index
    for (src, t), rows in local.cells.items():
        if not rows:
            continue
        i = next(iter(rows.values()))[0]
        if idx.lookup[i]["project"] != p:
            continue
        # Coalesce cell paragraphs, keeping their separate source ids. A single wide
        # cell with prose is not a data grid, even if it lives inside a Word table.
        occupied = defaultdict(list)
        text = {}
        width = {}
        for r, ids in rows.items():
            for j in ids:
                d = idx.lookup[j]
                if d["project"] != p or d["source"] != src:
                    raise ValueError("表格文件不一致")
                _, rn, c, w, base = idx.meta[j]["cell"]
                occupied[rn, c].append(j)
                width[rn, c] = w
                text[j] = d["text"]
        if len({c for r, c in occupied}) < 3:
            continue
        heading = []
        data = []
        caption = []

        def cell(r, c):
            return "/".join(uniq(text[x] for x in occupied.get((r, c), ())))

        for r, ids in sorted(rows.items()):
            cols = sorted({idx.meta[j]["cell"][2] for j in ids})
            vals = [cell(r, c) for c in cols]
            if not data and len(cols) == 1 and len(vals[0]) <= 72:
                caption.append(vals[0])
                continue
            if len(cols) < 2:
                continue
            head = any(
                DATE.search(v)
                or roles(v)
                or re.search("序号|指标|项目|年份|名称|类别|编号|分类|时间", v)
                for v in vals
            )
            numeric = any(re.search(r"\d", DATE.sub("", v)) and len(v) < 20 for v in vals[1:])
            if (
                not data
                and len(heading) < 4
                and (not heading and not numeric or head and not numeric)
            ):
                heading.append((r, cols))
                continue
            if not heading:
                continue
            data.append((r, cols))
        if not heading or not data:
            continue
        header = {}
        for r, cols in heading:
            for c in cols:
                for k in range(c, c + width[r, c]):
                    header.setdefault(k, []).append(cell(r, c))
        header = {c: "/".join(uniq(vals)) for c, vals in header.items()}
        if not any(roles(x) or DATE.search(x) for x in header.values()):
            continue
        prev = idx.lookup.get(i - 1) if type(i) == int else None
        if (
            prev
            and prev["source"] == src
            and len(prev["text"]) < 66
            and re.search("表|专栏|指标", prev["text"])
        ):
            caption.insert(0, prev["text"])
        desc = " ".join(caption)[:80]
        for r, cols in data:
            labels = []
            unit = ""
            fields = []
            # Only labels may be inherited across explicit vertical merges. A
            # measured value must still have its own coordinate in this row.
            inherited = {
                c: origin
                for j in rows[r]
                for origin, c in idx.meta[j].get("merged_left", ())
                if c not in cols and (origin, c) in occupied
            }
            for c in sorted(set(cols) | inherited.keys()):
                v = cell(inherited.get(c, r), c)
                h = header.get(c, "")
                if not usable(v) or h and not usable(h):
                    continue
                if "单位" in h and len(v) <= 16:
                    unit = v
                if re.fullmatch("序号|序|编号|序列|序数", h):
                    continue
                if c in inherited and (DATE.search(h) or roles(h)):
                    continue
                if (
                    (DATE.search(h) or roles(h) or (labels and re.search(r"\d", v)))
                    and h
                    and len(occupied[r, c]) == 1
                ):
                    fields.append((c, h, occupied[r, c][0]))
                elif re.search("[一-鿿a-zA-Z]", v) and len(v) <= 66:
                    labels.append(v)
            if fields and labels and not risky(desc):
                yield Row(src, t, r, desc, "/".join(labels), unit, tuple(fields))


def positive(q):
    s = affirmative(q) if EDIT.search(q) else q
    return re.sub(r"(?:不[用看取算问]|不要|别[看用管算动])[^，。；,;？?]*", "", s) or q


def row_score(label, q):
    z = normal(q)
    full = normal(label)
    options = uniq([full, normal(keytext(label)), *(normal(keytext(k)) for k in label.split("/"))])
    score = 0
    place = len(z) + 1
    for a in options:
        if len(a) < 2:
            continue
        if a in z:
            score = max(score, 12 + min(16, len(a)))
            place = min(place, z.index(a))
        else:
            shared = {w for w in terms(a) & terms(z) if not w.isdecimal()}
            value = sum(1 if len(w) == 2 else 1.6 for w in shared)
            score = max(score, min(13, value) + min(3, value * 3 / max(1, len(a))))
            if shared:
                place = min(place, min(z.index(w) for w in shared))
    return score, place


def order_columns(row, q, old):
    q = normal_num(q)
    dates = uniq(DATE.findall(q))
    wanted = roles(q)
    if "unit" in wanted and re.search("单位[是为按用不：]|为单位|单位换|单位看", q):
        wanted.discard("unit")
    out = []
    scored = []
    for c, h, i in row.cells:
        yh = set(DATE.findall(normal_num(h)))
        rh = roles(h)
        if c in old and KEEP.search(q) and not dates and not (wanted - {"unit"}):
            out.append((old.index(c), c))
        pos = [q.find(y) for y in dates if y in yh]
        rw = [re.search(pat, q).start() for role, pat in ROLE if role in rh & wanted]
        if not pos and not rw:
            continue
        rank = min(pos + rw)
        if yh and dates and not pos and not rw:
            continue
        # A shared year is not a unique key; the measure distinguishes actual and target.
        scored.append((rank, c, bool(pos), bool(rw), yh, rh))
    if out:
        return [c for _, c in sorted(out)]
    if (
        old
        and not dates
        and not wanted
        and not LIM.search(q)
        and (EDIT.search(q) or STICK.search(q) or KEEP.search(q))
    ):
        return [c for c in old if any(c == j for j, h, i in row.cells)]
    for rank, c, bydate, byrole, years, kinds in scored:
        if bydate and not byrole and any(y & years and a and b for _, _, a, b, y, k in scored):
            continue
        if (
            not bydate
            and byrole
            and dates
            and years
            and any(by and br and kinds & k for _, _, by, br, y, k in scored)
        ):
            continue
        out.append((rank, c))
    return uniq(c for _, c in sorted(out))


class Tables:
    def __init__(self, idx):
        self.idx = idx
        self.rows = lru_cache(maxsize=24)(lambda p: tuple(make_rows(idx, p)))

    def select(self, p, query, ranked, history=None):
        idx = self.idx
        if not getattr(idx, "context_index", None) or BIG.search(query):
            return
        last = (history or {}).get("grid") or {}
        seed = {d["id"]: j for j, d in enumerate(ranked[:15])}
        isgrid = bool(GRID.search(query) or last and (EDIT.search(query) or KEEP.search(query)))
        if re.search(
            r"不[从取看用].{0,4}表|表.{0,5}[上下前后].{0,5}[段文]|正文|那段|这段|段落|原句", query
        ):
            return
        explicit = bool(
            re.search(
                r"表|专栏|[该一这那上换几同行\d两三]列|[该一这那错上下换同]行|基期|属性|目标值|指标",
                query,
            )
        )
        if not explicit and not (last and isgrid):
            if sum(i in idx.context_index.info for i in list(seed)[:5]) < 3:
                return
            if ranked and ranked[0]["id"] not in idx.context_index.info and not GRID.search(query):
                return
        q = positive(query)
        date = set(DATE.findall(q))
        selector = set(IDENT.findall(q))
        past = (history or {}).get("question", "")
        shared = last.get("cols", [])
        carry = bool(
            last and (STICK.search(q) or KEEP.search(q) or EDIT.search(query) or GRID.search(q))
        )
        pool = []
        for row in self.rows(p):
            score, pos = row_score(row.label, q)
            same = carry and list(row.key) == last.get("table")
            if (
                same
                and row.row in last.get("rows", [])
                and (
                    not score
                    or re.search("这一[行项]|同[一行项]|该指标|上[一次]那行|同样的", query)
                )
            ):
                score += 4
            match = set(IDENT.findall(row.caption))
            if selector and match and not match & selector:
                continue
            bump = 3 * same + 6 * bool(selector & match)
            hit = max([0] + [max(0, 5 - seed[i] * 0.4) for c, h, i in row.cells if i in seed])
            years = {y for c, h, i in row.cells for y in DATE.findall(h)}
            if date and years:
                bump += 1.4 * len(date & years) - 2 * len(date - years)
            if row.unit and row.unit in q:
                bump += 1.5
            if not score and not hit and not same:
                continue
            pool.append((score + bump + hit, score, pos, row))
        pool.sort(key=lambda x: -x[0])
        if not pool:
            return
        base, score, _, best = pool[0]
        if base < 6 or score < 2.5 and not carry:
            return
        if not explicit and not last and score < 10:
            return
        if not explicit and not GRID.search(query) and not KEEP.search(query) and score < 8:
            return
        if not isgrid and (base < 14 or score < 6):
            return
        # Include plausible competitors instead of selecting the first row carrying a number.
        rows = [x for x in pool if x[0] >= max(3, base * 0.22)][:7]
        if not isgrid and not any(i in seed for _, _, i in best.cells):
            return
        packed = []
        bycode = {}
        records = []
        favored = []
        used = 0
        table = None
        for n, (weight, sim, pos, r) in enumerate(rows):
            previous = shared if list(r.key) == last.get("table") else []
            cols = order_columns(r, q, previous)
            if not cols and KEEP.search(query) and past:
                cols = order_columns(r, past, [])
            lines = []
            new = []
            label = chr(65 + n)
            for k, (c, h, i) in enumerate(r.cells, 1):
                d = idx.lookup[i]
                v = d["text"]
                if len(v) > 58 or len(h) > 58:
                    continue
                if "单位" in h and not re.search(
                    "什么单位|单位是什|单位也|单位和|单位、|计量单位", q
                ):
                    continue
                if len(r.cells) > 8 and cols and c not in cols:
                    continue
                code = label + str(len(new) + 1)
                lines.append(code + " " + h + "=" + v)
                new.append((code, (d, r, c, h)))
            if not new:
                continue
            title = (
                (r.caption + " " if r.key != table and r.caption else "")
                + r.label
                + (" 单位" + r.unit if r.unit else "")
            )
            txt = title + "｜" + "｜".join(lines)
            if used + len(txt) > 720 and packed:
                continue
            used += len(txt)
            packed.append(txt)
            table = r.key
            for code, (d, rr, col, h) in new:
                bycode[code] = (d, rr, col, h)
                records.append((d, d["text"], txt))
                if col in cols:
                    favored.append((-(weight + 2), cols.index(col), d))
        if not records:
            return
        return dict(
            lines=packed,
            codes=bycode,
            records=records,
            priority=[d for _, _, d in sorted(favored, key=lambda x: x[:2])],
            oldcols=shared if carry and list(best.key) == last.get("table") else [],
            caption=best.caption,
            exact=[r for weight, sim, pos, r in rows if sim >= 14],
        )
