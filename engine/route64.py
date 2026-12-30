"Dialog references, revision barriers and the bounded text allowed to reach the model."

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass

from journal64 import normal, terms

NUM = r"[0-9０-９零〇一二三四五六七八九十百千万两]+"

TURN = re.compile(
    r"(?:第|回到第?)\s*(" + NUM + r")\s*(?:轮|问|个问题|次提问|次问|条问题|条消息|次对话)"
)

FIRST = re.compile("最初|最早|最开始|开头那|一开始|最先|首轮|第一问|最前面|起初|最早那份")

ORD = re.compile("第(" + NUM + ")(?:份|部|篇|个文件|本)")

PREV = re.compile(
    r"(?:上上|上|前)(?:一|个)?(?:份|部|篇|本|个?文件|个?材料|份文档|份政策|个?文档)|刚切换前|切换之前|切换前|前一个文件|上个文件"
)

BACK = re.compile(
    "回到|再看|切回|转回|说回|回去|换回|回头|之前|先前|前面|上次|刚才|原来|找回|那[个份篇部套]|提过|聊过|讨论过|问过|提到"
)

EDIT = re.compile(
    "更正|修改为|改成|改问|改为|换成|换作|换到|重算|纠正|调整到|改按|不是.{1,40}(?:是|而是|改)|不对|弄反|说错|选错|记错|看错|填错|写错|应为|实际是|其实是|问错|换个|算错|改口"
)

CLEAN = {
    "清除上下文",
    "清空上下文",
    "重置上下文",
    "清除记忆",
    "忘掉上文",
    "忘掉之前的对话",
    "忘掉前面",
    "清除会话记忆",
}

ANOTHER = re.compile("另一份|另外一份|另一个文件|另一个文档|另一本|另一篇|另一部")

BOTH = re.compile("比较|对比|对照|两份|这两|差异|区别")

TITLECUE = re.compile(
    "那份|那篇|那本|那部|的文件|那版|那一份|那一版|这份|这个文件|该文件|那项|那套"
)

EXCLUDE = re.compile(
    "不是|不要看|别看|不看|不要用|不是指|不用|排除|别用|别按|不要查|别查|不是说|不是问|并非|不问"
)

GENERAL = {
    "文件",
    "规定",
    "实施",
    "意见",
    "通知",
    "暂行",
    "政策",
    "办法",
    "关于",
    "管理",
    "工作",
    "方案",
    "细则",
    "标准",
    "试行",
    "调整",
    "条例",
    "程序",
    "办法",
    "要点",
    "流程",
    "多久",
    "期限",
    "时间",
    "材料",
    "公文",
    "年度",
    "说明",
    "要求",
    "条件",
    "情况",
    "回到",
    "申请",
    "审批",
    "学校",
}


def number(s):
    s = unicodedata.normalize("NFKC", s).replace("两", "二").replace("〇", "零")
    if len(s) > 12:
        return 10**15
    if s.isnumeric() and s.isdecimal():
        return int(s)
    block = total = digit = 0
    for x in s:
        if x in "十百千":
            block += (digit or 1) * {"十": 10, "百": 100, "千": 1000}[x]
            digit = 0
        elif x == "万":
            total += (block + digit) * 10000
            block = digit = 0
        else:
            digit = 10 * digit + (
                "零一二三四五六七八九".index(x) if x in "零一二三四五六七八九" else int(x)
            )
    return total + block + digit


@dataclass
class Target:
    mode: str
    project: str = ""
    prev: dict | None = None
    rest: str = ""
    reason: str = ""


def scrub(s):
    return s.strip(" ?？、，,。！!：:;；")


def revised(s):
    # Remove explicitly superseded branches, retaining the subject before a correction.
    s = re.sub(
        r"(?:并非|不是|不问|别看|不要看|不用|不看|别按|别用)[^。；！？]{1,80}?(?:而是|改为|换成|应当是|应该是|改成|改问|[，,](?=是|改|换|而是|问的是))",
        " ",
        s,
    )
    s = (
        re.sub(
            r"(?<=[，,])(?:并)?不是\s*[0-9０-９.]+(?:万元|元|个月|天|岁|人|个|年|%|％)(?=[，,。！？?]|$)",
            "",
            s,
        )
        if re.search(r"^(?:实际|应该|应当|其实)?是\s*[0-9０-９.]+", s)
        else s
    )
    return scrub(s)


def trim_head(s):
    return scrub(
        re.sub(
            r"^(?:(?:麻烦|请你|请|帮我|我想|先|咱们|我|再|说回|回到|换回|切换到|切回|改用|改看|返回|还是|就|接着|继续|翻到|换到|转回|问下|查一下|再看|看下|说的是|之前|前面|看的|那个|刚才|切到|那份|这份|文件|的|按|用|翻|查|问|看|[，, ])+)",
            "",
            s,
        )
    )


def cue_head(q):
    s = re.split(r"[，,。；;？！?]|那(?:一)?份|那(?:个|一)?(?:部|篇|版|本)|那套|的文件", q)
    return trim_head(next((x for x in s if len(trim_head(x)) >= 2), ""))


class Router:
    def __init__(self, catalog):
        self.names = {}
        self.exact = defaultdict(set)
        for d in catalog:
            p = d["project"]
            t = d.get("title") or p
            self.names[p] = normal(t)
            for a in {t, p}:
                self.exact[normal(a)].add(p)
                if a.startswith("中华人民共和国"):
                    self.exact[normal(a[7:])].add(p)
        self.keys = sorted(self.exact, key=len, reverse=True)

    def alias(self, part, files):
        head = normal(part)
        if not head or len(head) > 70:
            return ""
        if head in self.exact:
            return next(iter(self.exact[head])) if len(self.exact[head]) == 1 else "?"
        wordset = {k for k in terms(head) if k not in GENERAL}
        if not wordset:
            return ""
        scored = []
        for p in files:
            title = self.names[p]
            hits = {k for k in wordset if k in title}
            if not hits:
                continue
            core = any(
                not k.isdigit() and (len(k) >= 3 or title.startswith(k) or k == head) for k in hits
            )
            if not core and len(hits) < 2:
                continue
            years = re.findall(r"(?:19|20)\d\d", head)
            if years and any(y not in title for y in years):
                continue
            scored.append((sum(len(x) - 1 for x in hits) + (4 if head in title else 0), p))
        if not scored:
            return ""
        scored.sort(reverse=True)
        if len(scored) > 1 and scored[0][0] - scored[1][0] < max(1, scored[0][0] * 0.18):
            return "?"
        return scored[0][1]

    def choose(self, query, m):
        q = scrub(query)
        fail = lambda msg: Target("stop", reason=msg)
        if q in CLEAN:
            return Target("clear")
        corrected = revised(q)
        if (
            re.search(r"(?:不是|别查|不看|别用|不要看|别看|不问|不用)\s*《", q)
            and q.count("《") == 1
            and "《" in corrected
        ):
            return fail("已排除所提到的资料，请指明新文件。")
        explicit = corrected or q
        quoted = re.findall("《([^《》]+)》", explicit)
        if len(quoted) > 1 and not BOTH.search(q) and EXCLUDE.search(q):
            offered = [
                a
                for a in quoted
                if not re.search(
                    "(?:不是|不看|不要|不用|不对|别用|别看|不问|别查|并非|不是说|不是问)\\s*$",
                    explicit.split("《" + a + "》", 1)[0],
                )
            ]
            if len(offered) == 1:
                quoted = offered
                explicit = explicit[explicit.index("《" + offered[0] + "》") :]

        def byfile(p, mode, text):
            if p == "?":
                return fail("有多份文件符合这个称呼，请补充年份或完整标题。")
            if not p:
                return fail("找不到所指文件，请补充完整标题。")
            return Target(mode, p, m.latest(p), scrub(text))

        if quoted:
            ids = []
            for x in quoted:
                names = self.exact.get(normal(x), set())
                if len(names) > 1:
                    return fail("有多份同名资料，请使用文件库中的唯一名称。")
                key = normal(x)
                # An unseen complete title is not a fuzzy reference. Short aliases
                # must be contained verbatim in one and only one visited title.
                matches = [p for p in m.positions if 3 <= len(key) <= 16 and key in self.names[p]]
                value = next(iter(names), "") or (matches[0] if len(matches) == 1 else "")
                if value in ("", "?"):
                    return fail("未能唯一确定书名号中的文件。")
                ids.append(value)
            if len(set(ids)) > 1:
                return Target("multi")
            p = ids[0]
            if re.search("(?:不是|不看|别查|别用|不要|不用)\\s*《", explicit):
                return fail("已排除该文件，请指明新范围。")
            return byfile(p, "explicit", re.sub("《[^》]+》", "", explicit))
        absolute = TURN.search(explicit)
        if absolute and not re.match(
            r"(?:[次轮]?审核|评审|复审|考试|抽签|招标|面试|考核|审批|评估|评选|分配|申报|复核|投票|公示|征集|遴选)",
            explicit[absolute.end() :],
        ):
            c = m.get(number(absolute[1]))
            if not c:
                return fail("该轮不在本版本的有效记忆中，或已清空。")
            return Target(
                "number",
                c["project"],
                c,
                scrub(
                    re.sub(
                        r"^(?:回到|回看|继续|再看|说回|还是|接着|沿用|接着问)?"
                        + re.escape(absolute[0])
                        + r"(?:的(?:文件|材料|那份|话题|问题))?",
                        "",
                        explicit,
                    )
                ),
            )
        # Unbracketed full titles preempt a weak conversation hint.
        hit = normal(explicit)
        for k in self.keys:
            if len(k) >= 4 and k in hit:
                names = self.exact[k]
                if len(names) != 1:
                    return fail("同名文件存在歧义。")
                p = next(iter(names))
                return byfile(p, "named", explicit)
        files = list(m.positions)
        ordinal = ORD.search(explicit)
        earliest = re.search(
            "(?:最早|最初|一开始|最先|最开始|起初)(?=.{0,9}(?:问|提|聊|查|看|说|谈|讨论|那份|那部|文件|那本|材料|那个|的那|那一|时候|的[，,]|第一|的主题|那张))|首轮(?:提问|说|问)|开头那|第一问|回到最初",
            explicit,
        )
        if re.search("最早(?:何|几|能|可|要|在|需|应|到|是|的日期|多|可以|多久)", explicit):
            earliest = None
        if ordinal or earliest:
            index = number(ordinal[1]) if ordinal else 1
            if not 1 <= index <= len(files):
                return fail("找不到对应的历史文件。")
            p = sorted(files, key=lambda f: m.positions[f][1])[index - 1]
            return Target(
                "first", p, m.get(m.positions[p][1]) if earliest else m.latest(p), explicit
            )
        if re.search("上上轮|前两轮|上上个问题", explicit):
            c = m.get(m.turn - 2)
            return (
                Target("number", c["project"], c, explicit) if c else fail("缺少对应的历史轮次。")
            )
        if PREV.search(explicit) or ANOTHER.search(explicit):
            i = 2 if "上上" in explicit else 1
            if len(files) <= i or (ANOTHER.search(explicit) and len(files) != 2):
                return fail("无法确定另一份材料。")
            return byfile(files[i], "previous", explicit)
        if files and (
            BACK.search(explicit)
            or EDIT.search(q)
            or TITLECUE.search(explicit)
            or re.search("切到|换到|改看|转到|再翻|换一份", explicit)
        ):
            head = cue_head(explicit)
            p = self.alias(head, files)
            if p:
                return byfile(p, "alias", explicit)
            if len(head) >= 2 and BACK.search(explicit):
                match = m.topic(head)
                if match:
                    return Target("topic", match["project"], match, explicit)
            if re.search("换一份|别的文件|其他文件|其他材料|换文件|另找|换个文件", explicit):
                return fail("请指明要换到哪份文件。")
        if re.fullmatch(
            r"(?:你好|谢谢|好的|再见|明白了|多谢|好|行|您好|在吗|好吧|知道了|不用了|了解|没事了)(?:你|您|了|啦|啊)?",
            q,
        ):
            return fail("可以继续查询具体条款。")
        if not m.head or m.dirty:
            return fail("当前没有可靠的文件范围，请提供文件名或引用有效轮次。")
        return Target("follow", m.head["project"], m.head, explicit)
