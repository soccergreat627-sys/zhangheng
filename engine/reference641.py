"Conversation-local explicit aliases, title disambiguation, and scope-only recovery."

import contextvars
import math
import re
from collections import Counter, defaultdict
from contextlib import contextmanager

from journal64 import Journal, normal, terms
from route64 import (
    BACK,
    CLEAN,
    EDIT,
    GENERAL,
    ORD,
    PREV,
    TITLECUE,
    TURN,
    Router,
    Target,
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


class CatalogRouter(Router):
    def __init__(self, catalog):
        super().__init__(catalog)
        self.grams = {p: terms(x) - GENERAL for p, x in self.names.items()}
        self.df = Counter(g for a in self.grams.values() for g in a)
        self.post = defaultdict(set)
        for p, gs in self.grams.items():
            for g in gs:
                self.post[g].add(p)
        self.idf = {
            k: math.log(1 + (len(self.names) + 1) / (1 + v)) * (len(k) - 1)
            for k, v in self.df.items()
        }

    def distinct(self, q, seen):
        raw = terms(q) - GENERAL
        relevant = sorted(x for x in raw if x in self.df)
        if not relevant:
            return ""
        pool = set().union(*(self.post[g] for g in relevant))
        years = set(re.findall(r"(?:19|20)\d\d", q))
        # Distinct jurisdiction names and editions should never be lost to a shared suffix.
        geo = {s[0] for s in re.finditer(r"[一-鿿]{2}(?:市|省|区|县)", q) if s[0] in self.post}
        scored = []
        for p in pool:
            title = self.names[p]
            overlap = self.grams[p].intersection(raw)
            if years and re.search(r"(?:19|20)\d\d", title) and not any(x in title for x in years):
                continue
            if geo and not any(k in title for k in geo):
                continue
            shared = {k for k in overlap if not k.isnumeric()}
            if len(shared) < 2 or not any(len(k) == 3 for k in shared):
                continue
            if p not in seen and len(shared) < 4:
                continue
            scored.append((sum(self.idf[g] for g in sorted(overlap)), p))
        if not scored:
            return ""
        scored.sort(reverse=True)
        if len(scored) > 1 and scored[1][0] > 0.87 * scored[0][0]:
            return "?"
        return scored[0][1]

    def choose(self, query, m):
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
                options = self.exact.get(normal(explicit[-1]), set())
                target = next(iter(options)) if len(options) == 1 else ""
            elif TURN.search(head):
                old = super().choose(head, m)
                target = old.project
            if not target:
                return deny("尚无明确文件，无法登记简称。")
            if key in self.exact or (key in saved and saved[key] != target):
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
            return super().choose(query, m)
        focus = revised(q)
        # Resolve exact aliases before anaphora. Do not silently apply several aliases.
        used = {k: p for k, p in saved.items() if k in normal(focus)}
        names = set(used.values())
        if len(names) > 1:
            return deny("本轮提到多份已登记资料，请分别询问或使用条款对照。")
        if used:
            p = next(iter(names))
            if any(k in normal(focus) and self.exact[k] != {p} for k in self.keys if len(k) >= 5):
                return deny("文件标题与会话简称指向不同材料。")
            label = max(used, key=len)
            clean = re.sub(re.escape(label) + r"(?:里|中|的)?", "", focus, flags=re.I)
            return Target("nickname", p, m.latest(p), scrub(clean))
        if PREV.search(q):
            return super().choose(query, m)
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
            p = self.distinct(title, m.positions)
            if p == "?" and (re.search("哪份|那份|那部|哪部|版本|年份|哪本", q) or EDIT.search(q)):
                return deny("相似资料无法唯一定位，请补充机构、年份或地区。")
            if p and p != "?" and (p in m.positions or len(terms(title) & self.grams[p]) >= 5):
                return Target("alias", p, m.latest(p), focus)
        out = super().choose(query, m)
        if (
            out.mode == "stop"
            and m.dirty
            and m.head
            and getattr(m, "last_scope", "") == m.head["project"]
            and EDIT.search(q)
        ):
            return Target("follow", m.head["project"], m.head, focus)
        return out


class AliasJournal(Journal):
    """Store explicit user settings atomically with their turn; never derive them from answers."""

    def __init__(self, path, revision):
        self._snapshot = contextvars.ContextVar("last_read", default=None)
        self._pending = contextvars.ContextVar("binding", default=None)
        super().__init__(path, revision)
        with self.db(True) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS labels(rev TEXT,sid TEXT,epoch INTEGER,alias TEXT,title TEXT,project TEXT,PRIMARY KEY(rev,sid,epoch,alias))"
            )
            db.execute(
                "CREATE TRIGGER IF NOT EXISTS drop_labels AFTER DELETE ON chats BEGIN DELETE FROM labels WHERE sid=OLD.sid AND rev=OLD.rev; END"
            )

    def _bind(self, db, sid, epoch, p, label):
        key = check_label(label)
        args = (self.rev, sid, epoch, key)
        old = db.execute(
            "SELECT project FROM labels WHERE rev=? AND sid=? AND epoch=? AND alias=?", args
        ).fetchone()
        if old and old[0] != p:
            raise ValueError("简称已被占用")
        db.execute("INSERT OR IGNORE INTO labels VALUES(?,?,?,?,?,?)", (*args, label, p))

    @contextmanager
    def db(self, write=False):
        with super().db(write) as db:
            yield db
            pending = self._pending.get()
            if write and pending:
                sid, target, label, local = pending
                self._bind(db, sid, self.state(db, sid)["floor"], target, label)
                if local:
                    db.execute("UPDATE chats SET dirty=0 WHERE rev=? AND sid=?", (self.rev, sid))

    def save(self, run):
        setting = parse_label(run["question"])
        if not setting:
            return super().save(run)
        label, rest, head = setting
        target = run["context"].get("project", "")
        snap = self._snapshot.get()
        if (
            not snap
            or snap.sid != run["session_id"]
            or snap.turn != run["context"]["turn"]
            or not getattr(snap, "label", None)
        ):
            return super().save(run)
        project, alias = snap.label
        if label != alias:
            raise ValueError("别名与确认记录不一致")
        local = run["status"] == "clarify" and not rest
        if local:
            target = project
        if target and target != project:
            raise ValueError("简称与所选资料不一致")
        if not target or run["status"] != "answered" and not local:
            return super().save(run)
        token = self._pending.set((run["session_id"], target, label, local))
        try:
            return super().save(run)
        finally:
            self._pending.reset(token)

    def load(self, sid):
        s = super().load(sid)
        with self.db() as db:
            s.aliases = {
                r[0]: r[1]
                for r in db.execute(
                    "SELECT alias,project FROM labels WHERE rev=? AND sid=? AND epoch=?", s.key
                )
            }
            s.last_scope = ""
            if s.dirty:
                r = db.execute(
                    "SELECT body FROM events WHERE rev=? AND sid=? AND n=?",
                    (self.rev, sid, s.turn - 1),
                ).fetchone()
                if r:
                    from journal64 import unpack

                    last = unpack(r[0])
                    if (
                        last.get("status") in ("abstained", "invalid")
                        and len(last.get("projects", [])) == 1
                    ):
                        s.last_scope = last["projects"][0]
        self._snapshot.set(s)
        return s

    def inspect(self, sid, *args):
        result = super().inspect(sid, *args)
        with self.db() as db:
            result["aliases"] = [
                dict(name=r[0], project=r[1])
                for r in db.execute(
                    "SELECT title,project FROM labels WHERE rev=? AND sid=? AND epoch=? ORDER BY alias",
                    (self.rev, sid, result["floor"]),
                )
            ]
        return result

    def change(self, sid, p, label, remove=False):
        with self.db(True) as db:
            floor = self.state(db, sid)["floor"]
            args = (self.rev, sid, floor)
            if remove:
                db.execute(
                    "DELETE FROM labels WHERE rev=? AND sid=? AND epoch=? AND alias=? AND project=?",
                    (*args, check_label(label), p),
                )
                return
            if not db.execute(
                "SELECT 1 FROM docs WHERE rev=? AND sid=? AND epoch=? AND project=?", (*args, p)
            ).fetchone():
                raise ValueError("请先查阅这份文件")
            self._bind(db, sid, floor, p, label)
