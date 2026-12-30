"Separate a user's file declaration from retrieval about the file's contents."

import json
import re
import time
import unicodedata
import zlib

from context61 import contrast
from journal64 import check_sid, compact, normal, pack, short, terms
from resolve65 import cancelled, edit_prefix, fresh
from resolve66 import DONT, STAY
from resolve66 import Ledger as LegacyLedger
from resolve66 import Resolver as Facets
from revision661 import declaration, topic
from route64 import CLEAN, EXCLUDE, ORD, PREV, TURN, Target, number, scrub
from studio642 import check_label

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


class Ledger(LegacyLedger):
    # Same transaction as V6.6, including the explicit unquoted title declaration.
    def save(self, run):
        snap = self._snapshot.get()
        if snap and snap.sid == run["session_id"] and snap.turn == run["context"]["turn"]:
            run["context"]["pending65"] = getattr(snap, "next_trail", {})
            run["context"]["file65"] = getattr(snap, "scope_decision", {})
        else:
            snap = None
        BLOCK = self.budget.block
        sid = check_sid(run["session_id"])
        if str(run["revision"]) != self.rev:
            raise ValueError("索引版本已变更")
        c = run["context"]
        q = run["question"]
        with self.db(True) as db:
            st = self.state(db, sid)
            n = st["n"] + 1
            floor = st["floor"]
            if db.execute(
                "SELECT 1 FROM retired WHERE rev=? AND sid=?", (self.rev, sid)
            ).fetchone():
                raise ValueError("已删除的会话不能再次写入")
            if c["turn"] != n:
                raise ValueError("会话已更新，请刷新再提问")
            clear = c.get("origin") == "clear"
            ok = bool(
                run["status"] == "answered"
                and c.get("project")
                and run["projects"] == [c["project"]]
                and not clear
            )
            good = (
                ok
                and bool(run.get("citations"))
                and all(x["project"] == c["project"] for x in run["citations"])
            )
            if ok and not good:
                raise ValueError("引用不在当前文件内")
            if clear:
                floor = n
            frame = compact(c) if good else None
            if frame:
                frame["focus"] = short(
                    c.get("focus"), max(220, self.budget.hint, self.budget.focus)
                )
            registered = False
            if snap and getattr(snap, "label", None) and not clear:
                parent, label = snap.label
                local = (
                    run["status"] == "clarify"
                    and not run["projects"]
                    and getattr(snap, "label_only", False)
                )
                # A user supplied exact full title is independent of the answer.
                identified = (
                    parent == c.get("project")
                    and run["projects"] == [parent]
                    and (
                        any(normal(x) == normal(parent) for x in re.findall("《([^》]+)》", q))
                        or (c.get("file65") or {}).get("declared") == [normal(label), parent]
                    )
                )
                if local or identified or (good and parent == c["project"]):
                    self._bind(db, sid, floor, parent, label)
                    if local:
                        registered = True
            project = frame["project"] if frame else ""
            dirty = (
                0
                if good or clear or registered
                else (
                    1 if run["status"] != "answered" or len(run["projects"]) != 1 else st["dirty"]
                )
            )
            raw = pack(run).encode()
            db.execute(
                "INSERT INTO chats VALUES(?,?,?,?,?,?,?) ON CONFLICT(rev,sid) DO UPDATE SET n=excluded.n,floor=excluded.floor,dirty=excluded.dirty,touched=excluded.touched",
                (self.rev, sid, q[:55], n, floor, dirty, time.time_ns()),
            )
            rid = db.execute(
                "INSERT INTO events(rev,sid,n,epoch,project,frame,question,raw,body) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    self.rev,
                    sid,
                    n,
                    floor,
                    project,
                    pack(frame) if frame else None,
                    q,
                    len(raw),
                    zlib.compress(raw, 4),
                ),
            ).lastrowid
            key = (self.rev, sid, floor)
            if frame:
                db.execute(
                    "INSERT INTO docs VALUES(?,?,?,?,?,?) ON CONFLICT(rev,sid,epoch,project) DO UPDATE SET n=excluded.n",
                    (*key, project, n, n),
                )
                grams = " ".join(
                    sorted(terms(frame["focus"] + " " + " ".join(frame.get("axes64", []))))
                )
                db.execute(
                    "INSERT INTO recall(rowid,scope,grams) VALUES(?,?,?)",
                    (rid, self.scope(sid, floor), grams),
                )
            if BLOCK and n > floor and (n - floor) % BLOCK == 0:
                # Extractive episode index. Only commits with checked evidence contribute.
                cards = [
                    json.loads(x[0])
                    for x in db.execute(
                        "SELECT frame FROM events WHERE rev=? AND sid=? AND epoch=? AND n>? AND frame IS NOT NULL ORDER BY n",
                        (*key, n - BLOCK),
                    )
                ]
                last = {x["project"]: x for x in cards}
                summary = dict(
                    start=n - BLOCK + 1,
                    end=n,
                    files=len(last),
                    accepted=len(cards),
                    items=[
                        dict(project=p, turn=x["turn"], topic=short(x["focus"], 44))
                        for p, x in sorted(last.items(), key=lambda y: -y[1]["turn"])[:4]
                    ],
                )
                db.execute("INSERT INTO episodes VALUES(?,?,?,?,?)", (*key, n, pack(summary)))


class Resolver(Facets):
    def choose(self, q, m):
        result = super().choose(q, m)
        label = getattr(m, "label", None)
        if label and result.project == label[0] and self.explicit(q) == result.project:
            m.scope_decision["declared"] = [normal(label[1]), label[0]]
        return result

    def explicit(self, q):
        raw = normal(q)
        matches = [k for k in self.keys if len(k) >= 6 and k in raw]
        maximal = [k for k in matches if not any(k != v and k in v for v in matches)]
        if len(maximal) != 1:
            return ""
        ids = self.exact[maximal[0]]
        if len(ids) != 1:
            return ""
        if "《" in q and any(normal(t) not in self.exact for t in re.findall("《([^》]+)》", q)):
            return ""
        return next(iter(ids))

    def bind_name(self, q, m, mark):
        lead = q[: mark.start()]
        name = mark[1]
        p = self.explicit(lead)
        if DENY.search(lead):
            return Target("stop", reason="被排除的文件不能用于登记简称。")
        if not p and "《" not in lead:
            if TURN.search(lead):
                p = super().decide(lead, m).project
            elif m.trail:
                guess = self.facets(lead, m)
                if guess:
                    p = guess.project
            elif (PRONOUN.search(lead) or len(lead) <= 6) and m.head and not m.dirty:
                p = m.head["project"]
                verified = self.titles.extract(lead)
                if any(len(w) >= 3 and ps and p not in ps for w, ps in verified):
                    p = ""
            elif m.last_scope and PRONOUN.search(lead):
                p = m.last_scope
            elif not m.head or MOVE.search(lead):
                guess = self.facets(lead, m)
                if guess:
                    p = guess.project
        if not p:
            return Target("stop", reason="需要先确定资料范围，尚未登记该名称。")
        if not usable(name, m.aliases, self.exact, p):
            return Target("stop", reason="该简称已占用或不适合登记。")
        tail = scrub(q[mark.end() :])
        if "《" in tail or TURN.search(tail):
            return Target("stop", reason="登记后不能同时跳转另一份资料。")
        m.label = p, name
        if not tail:
            m.label_only = True
            return Target("stop", reason="已登记本会话简称“" + name + "”。")
        return fresh(p, m, "nickname", tail)

    def history(self, q, m, base):
        """Reroute only inside a conversation. Query words cannot invent unseen file names."""
        if len(m.positions) < 2 or not hasattr(self.idx, "cx61"):
            return
        options = list(m.positions)[: self.budget.files]
        if base and base not in options:
            options.append(base)
        if any(p not in self.idx.cx61.files for p in options):
            return
        cue = BACK.search(q)
        p, margin, count, ratio = contrast(self.idx, q, options, m.recent)
        if p == base:
            return
        if (
            count >= (2 if cue else 5)
            and margin >= (3 if cue else 9)
            and ratio >= (1.45 if cue else 2.25)
        ):
            return fresh(p, m, "topic", q)

    def decide(self, q, m):
        q = scrub(unicodedata.normalize("NFKC", q))
        key = normal(q)
        if not q or q in CLEAN:
            return self.route(q, m)
        mark = marker(q)
        if mark:
            return self.bind_name(q, m, mark)
        if "《" in q or self.explicit(q) or PREV.search(q) or ORD.search(q):
            return self.route(q, m)
        if re.search("清空|重置|忘掉", q):
            return self.route(q, m)
        if TURN.search(q):
            r = self.route(q, m)
            if r.mode == "stop" and not EXCLUDE.search(q):
                p = declaration(m, number(TURN.search(q)[1]))
                if p in self.names:
                    return Target("number", p, None, q)
            return r
        if cancelled(q) and len(q) < 12:
            return self.route(q, m)
        # Resolve aliases before interpreting document text or editing any field.
        if any(k in key for k in m.aliases):
            return self.route(q, m)
        if DONT.search(q) and STAY.search(q):
            return super().decide(q, m)
        focus = (m.head or {}).get("project") if not m.dirty else m.last_scope
        if UNCERTAIN.search(q) and not STAY.search(q):
            clues = self.titles.extract(q)
            pool = set(self.names)
            atoms = []
            for word, ids in sorted(clues, key=lambda it: (-len(it[0]), len(it[1]))):
                if len(word) >= 3 and len(pool & ids) >= 2:
                    pool &= ids
                    atoms.append(word)
            if atoms:
                return self.ask_more(m, pool, atoms)
        if m.trail or not focus:
            return super().decide(q, m)
        if BACK.search(q):
            ref = topic(m, q)
            if ref:
                return fresh(ref["project"], m, "topic", q, ref)
        # A title switch needs its own affirmative identity evidence. Content words
        # such as the subject of an annex are not a grant to leave the current file.
        clue = edit_prefix(q)
        lead = re.split("[。，,；;！？?]", clue)[0]
        words = self.titles.extract(lead)
        strong = any(
            len(w) >= 2 and any(self.names[p].startswith(w) for p in ps) and focus not in ps
            for w, ps in words
        )
        file_cue = bool(
            MOVE.search(lead)
            or BACK.search(q)
            or re.search("找|切|回|换|查|指的|另|再看|版|发的|那[本份部]", q[:18])
        )
        if (
            CONTENT.search(lead)
            and not strong
            and not BACK.search(lead)
            and not re.search("版本|发文|年版|地区|单位换", lead)
        ):
            file_cue = False
        if not file_cue and not strong:
            if not CONTENT.search(q) and not STAY.search(q):
                t = self.history(q, m, focus)
                if t:
                    return t
            return Target("follow", focus, m.latest(focus) if not m.dirty else None, q)
        result = super().decide(q, m)
        if result.mode in (
            "explicit",
            "number",
            "previous",
            "first",
            "multi",
            "nickname",
            "clear",
            "named",
        ):
            return result
        if result.project and result.project != focus and result.project not in m.positions:
            matched = [w for w, ids in words if result.project in ids and focus not in ids]
            if (
                not strong
                and sum(map(len, matched)) < 5
                and not re.search("版|单位|部门|地区|年份|机构|同年|同城", lead)
            ):
                if CONTENT.search(q):
                    return Target("follow", focus, m.latest(focus), q)
                return Target("stop", reason="当前线索不能确认新的资料范围。")
        if result.mode in ("stop", "follow") and BACK.search(q) and not m.trail:
            pick = self.history(q, m, focus)
            if pick:
                return pick
        return result
