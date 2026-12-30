"""Resolve typed historical references before falling back to similarity.

The ordinal is an address in a particular collection. A turn number is not a
document rank. A document rank uses first successful access within this epoch,
not the order of the current MRU cache. A business item has neither meaning.
"""

from dataclasses import dataclass
import re
from unicodedata import normalize

from engine.documents.articles import ART
from engine.routing.references import NUM, TURN, number

ORDINAL = re.compile("第(" + NUM + ")")
DOCUMENTS = (
    "文件",
    "文档",
    "公文",
    "资料",
    "制度",
    "法规",
    "材料",
    "办法",
    "规定",
    "政策",
    "合同",
    "通知",
)
CLASSIFIERS = ("份", "本", "部", "篇", "个")
ACTIONS = (
    "打开",
    "查阅",
    "阅读",
    "翻过",
    "点开",
    "调出",
    "查看",
    "选中",
    "看过",
    "查询",
    "提过",
    "讨论",
    "聊过",
    "查过",
    "浏览",
    "访问",
)
DISCOURSE = (
    "回",
    "之前",
    "刚才",
    "前面",
    "最初",
    "上次",
    "开头",
    "切",
    "换",
    "先后",
    "历史",
    "顺序",
)
BREAKS = "，,。；;：:！!？?"
CONTENT = (
    "项",
    "条件",
    "申请",
    "阶段",
    "月",
    "年度",
    "人",
    "工作日",
    "季度",
    "问题",
    "指标",
    "名单",
    "步骤",
    "表格",
    "单位",
    "类别",
    "情形",
    "档",
    "主体",
    "期限",
)


@dataclass(frozen=True)
class Address:
    collection: str
    ordinal: int
    end: int
    start: int


def mentions(text):
    for match in ORDINAL.finditer(text):
        n = number(match[1])
        tail = text[match.end() :]
        if turn := TURN.match(text, match.start()):
            yield Address("turn", n, turn.end(), match.start())
            continue
        if tail.startswith(("条", "款", "节", "章", "编", "页", "列", "行", "项", "段")):
            continue
        unit = next((c for c in CLASSIFIERS if tail.startswith(c)), "")
        words = tail[len(unit) :]
        if words.startswith(CONTENT):
            continue
        # Bind the nearest document noun within this noun phrase, not a noun
        # beyond an intervening article, punctuation or another ordinal.
        stop = next(
            (j for j, x in enumerate(words[:16]) if x in BREAKS + "第"), min(16, len(words))
        )
        phrase = words[:stop]
        prior = text[max(0, match.start() - 18) : match.start()]
        nouns = sorted((phrase.index(k), -len(k)) for k in DOCUMENTS if k in phrase)
        action = any(k in prior + phrase for k in ACTIONS)
        refer = action or any(k in prior for k in DISCOURSE)
        if nouns:
            i, neg = nouns[0]
            if i and not action:
                continue
            if not unit and not action:
                continue
            if (
                not refer
                and not ART.search(text)
                and not phrase[i:].startswith(("文件", "文档", "公文"))
            ):
                continue
            end = match.end() + len(unit) + i - neg
        elif (
            unit
            and unit != "个"
            and not phrase.strip("的里中")
            and (refer or ART.search(text) or not words)
        ):
            end = match.end() + len(unit)
        else:
            continue
        yield Address("document", n, end, match.start())


def locate(text, m):
    """Return None for ordinary search, an empty key for an unresolved address."""
    text = "".join(normalize("NFKC", text).split())
    if "《" in text or "》" in text:
        return
    refs = list(mentions(text))
    if not refs:
        return
    # Replay commands, e.g. '再答第3问', have their own original-turn resolver.
    if len(refs) == 1 and refs[0].collection == "turn" and not ART.search(text):
        return
    if len(refs) > 1 or any(
        x in text[: refs[0].start] for x in ("不要", "不是", "别看", "不查", "排除", "倒数")
    ):
        return "", None, ""
    ref = refs[0]
    if ref.collection == "turn":
        frame = m.get(ref.ordinal)
    else:
        order = sorted(m.positions, key=lambda key: m.positions[key][1])
        frame = m.latest(order[ref.ordinal - 1]) if 1 <= ref.ordinal <= len(order) else None
    if not frame:
        return "", None, ""
    # Only discard a routing preamble before the first content operation.
    tail = text[ref.end :].strip(BREAKS).removeprefix("的").strip(BREAKS)
    if ART.search(text[: ref.start]) or (tail and not ART.search(tail)):
        tail = text[: ref.start] + text[ref.end :]
    return frame["project"], frame, tail.strip(BREAKS)


def resolve(s, rt):
    store = rt.context.store
    task = rt.context.task
    m = store.journal.view
    q = s["question"]
    if (
        task.intent_plan.project
        or m.trail.get("offered_projects")
        or any(title in q for title in store.title_index.exact if len(title) >= 4)
    ):
        return
    result = locate(q, m)
    if result is None:
        return
    project, frame, content = result
    if not project:
        m.scope_decision = dict(
            mode="stop", channel="address", anchored=False, candidates=0, fromPending=False
        )
        return dict(
            context=dict(
                turn=m.turn, project="", article="", origin="clarify", based_on=0, anchors=[]
            ),
            projects=[],
            status="clarify",
            intent="memory",
            answer="无法在当前会话范围内唯一定位该文件或轮次，请提供完整文件名。",
        )
    task.resolved_address = (project, frame, content)
    task.log("历史定位", f"按会话顺序回查《{project}》，对应第 {frame['turn']} 轮")
    if content:
        task.intent_plan = store.intents.predict(content)
