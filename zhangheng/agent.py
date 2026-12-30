"Bounded evidence-seeking policy, question memory, and template workflow."

from __future__ import annotations

import re
from dataclasses import dataclass, field
from time import perf_counter

from zhangheng.search import canonical, grams, risky

PLANS = {
    "bid": (
        "投标要点核对单",
        [
            ("项目与工期", ["项目概况", "计划工期"]),
            ("递交与开标", ["投标截止时间", "开标时间", "现场踏勘地点", "澄清提问截止时间"]),
            ("报价与担保", ["最高投标限价", "投标保证金", "履约保证金"]),
            ("文件与资格", ["技术标", "联合体"]),
        ],
    ),
    "risk": (
        "风险评估与应急简报",
        [
            ("风险识别", ["风险防控", "风险等级", "风险响应卡"]),
            ("公众沟通", ["居民意见征集渠道", "风险台账复核频率"]),
            ("应急演练", ["桌面演练启动口令", "首次简报"]),
            ("复盘与归档", ["复盘会议地点", "复盘纪要", "归档正本份数"]),
        ],
    ),
    "archive": (
        "材料移交核对单",
        [
            ("归档要求", ["归档正本份数", "电子材料文件名格式", "纸质卷宗移交期限"]),
            ("移交清单", ["材料名称文件格式接收部门"]),
            ("借阅与处置", ["借阅申请审批人", "到期销毁清册"]),
        ],
    ),
}

DECLINE = "现行资料中没有找到足以回答这个问题的证据。请核对项目名，或补充相关文件后再查。"

MAX_TASKS, MAX_MODEL_CALLS = 12, 4


def scope(question, names):
    present = []
    for name in sorted(names, key=len, reverse=True):
        if name in question:
            present.append((question.index(name), name))
            question = question.replace(name, " ")
    return [p for _, p in sorted(present)], question


def value_of(text):
    # Conservative disagreement check: identical field, different scalar values.
    values = []
    for clause in re.split(r"[,，；。;\n]", text):
        m = re.fullmatch(r"(.{2,35}?)(?:为|是|[:：]|按)(.{1,60})", clause.strip())
        if m and re.search(r"\d|[一二三四五六七八九十]份", m[2]):
            values.append((canonical(m[1]), m[2].strip()))
    return dict(values)


def disagreement(query, selected, hits):
    for key, value in value_of(selected["text"]).items():
        if len(key) < 2 or not (key in canonical(query) or canonical(query) in key):
            continue
        for hit in hits:
            other = hit.doc
            if other["source"] == selected["source"]:
                continue
            alternative = value_of(other["text"]).get(key)
            if alternative and alternative != value:
                return other


def matches_fields(q, doc):
    """Do not accept an answer to a neighbouring field, even after model query expansion."""
    key = canonical(q)
    body = canonical(doc["text"])
    # Require a row identifier, not just a shared column heading.
    if doc["kind"] == "table":
        if re.search("多少|几[份名家件人个套]", q) and not re.search(
            r"\d|[一二三四五六七八九十百千万两]+(?:台|套|把|只|件|份|个|位|张|副|组|人|艘|座|米|日历天|工作日|日|天|年|个月|小时|分钟|条)",
            doc["text"],
        ):
            return False
        label = re.split("[：:]", doc["text"].split("｜")[0])[-1]
        if len(label) >= 2 and label not in q and not set(grams(label)) & set(grams(key)):
            return False
    for attr in (
        "投标保证金",
        "履约保证金",
        "投标截止时间",
        "开标时间",
        "响应卡",
        "风险等级",
        "账号",
        "开户行",
        "收款银行",
        "联行号",
        "电话",
        "邮箱",
        "邮编",
        "身份证",
        "预付款",
        "中标单位",
        "中标金额",
        "仲裁",
        "合同编号",
        "合同总价",
        "税率",
        "违约金",
    ):
        if attr in key and attr not in body and attr not in canonical(doc["title"]):
            return False
    article = re.search(r"第[一二三四五六七八九十百千万零〇0-9]+条", q)
    if article and article[0] not in doc["title"] + doc["text"]:
        return False
    return True


def supported(q, h):
    key = canonical(q)
    if len(key) < 2 or (h.support < 0.34 and not (h.cosine >= 0.71 and h.support >= 0.15)):
        return False
    if "渠道" in key and "渠道" not in h.doc["text"] and h.support < 0.70:
        return False
    return matches_fields(q, h.doc)


@dataclass
class Task:
    index: object
    model: object
    start: float = field(default_factory=perf_counter)
    trace: list = field(default_factory=list)
    citations: list = field(default_factory=list)
    ranking: list = field(default_factory=list)
    calls: int = 0
    tokens: int | None = 0
    failures: int = 0

    def record_usage(self, used):
        """Preserve missing counts across retries and provide a label for this call."""
        if used is None:
            self.tokens = None
            return "未提供"
        if self.tokens is not None:
            self.tokens += used
        return used

    def log(self, tool, detail, start=None):
        self.trace.append(
            dict(
                tool=tool,
                detail=detail,
                ms=round((perf_counter() - start) * 1000, 2) if start else 0,
            )
        )

    def cite(self, doc):
        for source in self.citations:
            if source["id"] == doc["id"]:
                return source["n"]
        self.citations.append(dict(doc, n=len(self.citations) + 1))
        return len(self.citations)

    def lookup(self, project, query, *, exact=False):
        """At most two observations for a subtask. Exact template lookups skip model calls."""
        original, extra = query, False
        seen = {}
        while True:
            begin = perf_counter()
            hits = self.index.search(query, project, 8)
            self.ranking.append([h.doc["id"] for h in hits])
            self.log(
                "检索原文" if not extra else "改写检索",
                f"{project} · {query} · {len(hits)} 条候选",
                begin,
            )
            for hit in hits:
                seen[hit.doc["id"]] = hit
            valid = [
                h
                for h in hits
                if supported(query, h) and (not extra or matches_fields(original, h.doc))
            ]
            chosen = valid[0] if valid else None
            # Direct, unambiguous field matches can be read without a model round trip.
            certain = (
                chosen
                and chosen.support >= 0.95
                and chosen.doc["kind"] != "table"
                and (len(valid) == 1 or chosen.score - valid[1].score > 0.20)
            )
            if certain and self.model and not exact:
                self.log("直接读取", "字段明确且无相近候选，跳过模型请求")
            if (
                hits
                and not exact
                and not certain
                and self.model
                and self.calls < MAX_MODEL_CALLS
                and not self.failures
            ):
                self.calls += 1
                begin = perf_counter()
                try:
                    items = hits[:4]
                    action, tokens = self.model.propose(f"{project} {original}", items, not extra)
                    tokens = self.record_usage(tokens)
                    proposal = items[action["choice"] - 1]
                    tool = action["action"]
                    self.log(
                        "模型选择", f"{tool} · 候选 {action['choice']} · {tokens} tokens", begin
                    )
                    # Model cannot change scope, introduce unsupported facts or suppress strong evidence.
                    if (
                        tool == "read"
                        and proposal in valid
                        and proposal.score >= chosen.score - 0.10
                    ):
                        chosen = proposal
                        self.log("执行选取", "原文字段校验通过")
                    elif tool == "abstain" and chosen and chosen.support < 0.44:
                        chosen = None
                    elif tool == "search" and not extra and (not chosen or chosen.support < 0.6):
                        rewrite = action["query"]
                        if (
                            not risky(rewrite)
                            and set(grams(canonical(rewrite))) & set(grams(canonical(original)))
                            and rewrite != query
                            and not scope(rewrite, self.index.projects)[0]
                        ):
                            query, extra = rewrite, True
                            continue
                except Exception as exc:
                    self.failures += 1
                    self.log("模型降级", type(exc).__name__ + " · 本轮继续本地检索", begin)
            if not chosen:
                return []
            if extra and not set(grams(canonical(original))) & set(
                grams(canonical(chosen.doc["text"]))
            ):
                return []
            doc = chosen.doc
            self.log(
                "读取证据", f"{doc['source']} · {doc['locator']} · 匹配度 {chosen.support:.2f}"
            )
            other = disagreement(original, doc, seen.values())
            if other:
                self.log("冲突校验", "相同字段存在不同数值，保留双方原文")
                return [doc, other]
            return [doc]

    def draft(self, template, project, note):
        title, fields = PLANS[template]
        self.log("锁定模板", f"{title} · {len(fields)} 节 · 固定顺序")
        lines = [f"{project} · {title}"]
        missing, conflicts = 0, 0
        if note:
            lines.append("写作备注（供审核人参考）　" + " ".join(note.split()))
        for i, (section, queries) in enumerate(fields, 1):
            lines.append(f"## {i:02}  {section}")
            for q in queries:
                rows = self.lookup(project, q, exact=True)
                if q in {"项目概况", "风险防控"}:
                    lead = next(
                        (
                            d
                            for d in self.index.docs
                            if d["project"] == project and d["title"].endswith(q)
                        ),
                        None,
                    )
                    if lead:
                        rows = [lead]
                multiple = q in {"材料名称文件格式接收部门", "风险响应卡"}
                if multiple:
                    rows = [
                        h.doc
                        for h in self.index.search(q, project, 20)
                        if (
                            h.doc["kind"] == "table" and "接收部门" in h.doc["text"]
                            if "材料名称" in q
                            else "响应卡" in h.doc["text"]
                        )
                    ]
                if not rows:
                    missing += 1
                    lines.append("待补材料　" + q)
                if len(rows) > 1 and not multiple:
                    conflicts += 1
                    lines.append(f"需核对　{q}存在不同记载，请确认后再使用。")
                for doc in sorted(rows, key=lambda d: d["id"]):
                    line = f"{doc['text']} [{self.cite(doc)}]"
                    if line not in lines:
                        lines.append(line)
        if not self.citations:
            return "abstained", DECLINE
        self.log("等待人工审核", f"{missing} 个缺项 · {conflicts} 项冲突 · 通过后可导出")
        return "pending", "\n".join(lines)

    def answer(self, projects, queries):
        results, missing, conflict = [], [], False
        for project in projects:
            link = ""
            for q in queries:
                follows_link = link and ("记录" in q or re.search("该卡|这张卡|对应卡", q))
                if follows_link:
                    q = link + re.sub(r"这张卡|该卡|对应卡|响应卡", "", q)
                    self.log("沿线索追查", f"从上条原文提取「{link}」，在同一项目继续查询")
                docs = self.lookup(project, q)
                if follows_link and any(link not in d["text"] + d["title"] for d in docs):
                    docs = []
                if not docs:
                    missing.append((project, q))
                    continue
                conflict |= len(docs) > 1
                for doc in docs:
                    m = re.search(
                        r"(?:响应卡|处置卡|预案编号)(?:为|是|[:：])([^，；。,\s]{2,16})",
                        doc["text"],
                    )
                    if m:
                        link = m[1]
                    line = f"{project}　{doc['text']} [{self.cite(doc)}]"
                    if line not in results:
                        results.append(line)
        self.log("核对引用", f"{len(self.citations)} 条原文 · {len(missing)} 项无充分依据")
        if not results:
            return "abstained", DECLINE
        if missing and not conflict:
            self.citations.clear()
            return (
                "abstained",
                "部分事项缺少依据，无法完整回答。请补充相关资料，或分别查询各个事项。",
            )
        if conflict:
            results.insert(0, "现行文件记载不一致，无法确定唯一值。请核对签发顺序或补充更正文件。")
        for p, q in missing:
            results.append(f"{p}　「{q}」未找到充分依据。")
        return ("conflict" if conflict else "answered"), "\n\n".join(results)
