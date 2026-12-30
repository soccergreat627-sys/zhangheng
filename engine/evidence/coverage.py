"A quoted span proves its text, not its applicability to a new fact pattern.\n\nFor compact prose scenarios, require a witness in the cited rule or the\nstructurally attached introduction. Ordinary attribute/pronoun continuations,\nexplicit reading, numerical checks and table lookups use their existing path.\nNo past answer is evidence that the user's new condition holds."

import re
from unicodedata import normalize

from engine.documents.articles import ART
from engine.evidence.assignment import dimension
from zhangheng.search import risky

_LEAD = re.compile(
    r"^(?:请问|请帮我|帮我|我是说|如果是|要是|假如|假设|如果|对于|关于|假若|换成|改成|改为|改问|那如果|那要是|那我|那么|那|我|有人|在|也|又|再|请|问|是|有|当|,)+"
)

_ACTION = re.compile(
    r"(?:会被|应该|应当|该|要|得|将|能|会|被|是|应)?(?:怎样|怎么办|怎么|如何|咋|会不会|能不能|是否可以|能否|可否|是不是|是否)"
)

_ONLY_CONTEXT = re.compile(
    r"^(?:这|那|该|其|他|她|它|我|本人|自己|这个|那个|这类|那类|此类|这种|那种|情况|情形|"
    r"之前|前面|上面|刚才|如果|还有|另外|其他|其它|剩下|相同|同样|一样|继续|其中|上次|"
    r"以上|本条|上条|前者|后者|之前的|前面的|第一项|第二项|可以|需要|不能|应该|有没有|有无|能不能|是否|要不要|到底|具体|一般|还|最|更|的){1,6}$"
)

_FIELD = re.compile(
    r"^(?:申请|办理|相关|具体|所需|需要|其他|办理的)?(?:流程|条件|标准|要求|材料|手续|依据|原文|条文|程序|方式|方法|费用|成本|收费|时间|期限|金额|时限|地点|地址|电话|联系|例外|结果|后果|影响|其他|其他人|主体|对象|责任|例子|原因|区别|规定|政策|单位|说明|部门)$"
)

_REDIRECT = re.compile(
    r"(?:依照|按照|根据|参照|按|适用|详见|依据|见|遵照|执行|遵守|依)[^。；;]{0,16}《[^》]{2,80}》"
)

_LETTERS = re.compile(r"[a-z\u3400-\u9fff]{2,18}$")

_SPEECH = re.compile(
    r"(?:的)?(?:的情况|这种情况|这种情形|的话|情况下|这种|情形下|的时候|之后|了|的|时)$"
)


def _fold(s):
    return "".join(normalize("NFKC", s).casefold().split())


def scenario(q):
    """Extract a stated case, not a requested field, an amount or a pronoun."""
    text = _fold(q).strip("?。!，,;").split(",按顺序核对", 1)[0]
    if "《" in text or ART.search(text) or len(text) > 43:
        return ""
    text = _LEAD.sub("", text)
    predicate = _ACTION.search(text)
    if predicate:
        subject = text[: predicate.start()].strip(",，")
    elif text.endswith("呢"):
        subject = text[:-1]
        if dimension(subject) or re.search(
            r"谁|什么|多少|多长|几[个次天年月人]|哪[几些里个种家]|多久", subject
        ):
            return ""
    else:
        return ""
    subject = _SPEECH.sub("", subject)
    if (
        not _LETTERS.fullmatch(subject)
        or _ONLY_CONTEXT.fullmatch(subject)
        or _FIELD.fullmatch(subject)
        or re.search("其中|分别|还有|这[个种项些份]|上[一轮]|前[面者]|同样", subject)
    ):
        return ""
    return subject


def _scope(idx, d):
    """Use same-source governing text, never arbitrary neighboring rows."""
    m = idx.meta.get(d["id"], {})
    links = m.get("links", {})
    result = [d["text"]]
    for i in [*links.get("lead", ()), *links.get("path", ())[-2:]]:
        parent = idx.lookup.get(i)
        if (
            not parent
            or parent["project"] != d["project"]
            or parent["source"] != d["source"]
            or parent.get("version") != d.get("version")
            or i == d["id"]
        ):
            continue
        info = idx.meta.get(i, {})
        if i in links.get("lead", ()):
            result.append(parent["text"][:152])
        elif (
            info.get("kind") == "article"
            and m.get("article")
            and m["article"] == info.get("article")
        ):
            result.append(re.split("[。；;]", parent["text"], 1)[0][:152])
        elif info.get("kind") in ("heading", "section") and len(parent["text"]) <= 64:
            result.append(parent["text"])
    return "\n".join(_fold(part) for part in result)


def _coverage(name, body):
    # Count covered character positions, not token frequency. This allows a
    # modifier to be separated from its noun while discouraging a generic prefix.
    hit = set()
    for i in range(len(name) - 1):
        if name[i : i + 2] in body:
            hit.update((i, i + 1))
    return len(hit)


def check(s, task):
    """Return a non-answer when an otherwise valid quote addresses another case."""
    if (
        not s.get("bound")
        or s.get("direct")
        or len(s.get("projects", [])) != 1
        or getattr(task, "extraction_mode", "") == "matrix"
        or getattr(task, "grid", None)
    ):
        return
    name = scenario(s["effective"])
    if not name or risky(name):
        return
    idx = task.index
    rows = [d for d, a, b in s["bound"].values()]
    if any(idx.meta.get(d["id"], {}).get("cell") for d in rows):
        return
    scopes = [_scope(idx, d) for d in rows]
    coverage = max(_coverage(name, source) for source in scopes)
    if any(name in source for source in scopes):
        return
    # Short spelling variants and colloquial paraphrases often keep most
    # characters but move their boundaries. Preserve these unless a different
    # rule supplies the full case and none of the selected rules do.
    shared = max(sum(c in source for c in name) for source in scopes)
    alternatives = {}
    redirected = False
    exact_elsewhere = False
    for i in task.ranking[-1][:20] if task.ranking else ():
        d = idx.lookup.get(i)
        if not d or d["project"] != s["projects"][0]:
            continue
        body = _fold(d["text"])
        if name in body:
            exact_elsewhere = True
        score = _coverage(name, body)
        if not score or score < coverage:
            continue
        article = idx.outline.by_id[i][1]
        if article and not risky(d["text"]):
            alternatives.setdefault(article, i)
            redirected |= bool(_REDIRECT.search(body))
    split = max(
        _coverage(name, part) for source in scopes for part in re.split("[,;。!?\n]", source)
    )
    conflict = exact_elsewhere and (
        (coverage * 3 < len(name) * 2 and shared < len(name))
        or (len(name) >= 4 and split * 2 <= len(name))
    )
    # An ambiguous general rule and a separate cross-reference can both
    # mention the same broader topic without covering the narrower case.
    ambiguous = (
        len(alternatives) > 1
        and redirected
        and coverage * 2 <= len(name)
        and shared < len(name)
        and not exact_elsewhere
    )
    unrelated = not coverage and shared * 3 < len(name) * 2
    if not (conflict or ambiguous or unrelated):
        return
    article_ids = sorted(alternatives, key=alternatives.get)[:3]
    pointers = "、".join(article_ids)
    if ambiguous:
        message = f"检索到的相关条文适用条件不同，无法确认哪一条适用于“{name}”。"
    else:
        message = f"目前找到的原文不足以直接回答“{name}”这一情形。"
    if pointers:
        message += f"可先查阅{pointers}的原文，核对适用范围。"
    else:
        message += "可以换用文件中的表述，或指定条号查看原文。"
    task.log("适用范围复核", f"当前情形与引文缺少直接对应，已拦截 {len(rows)} 个摘录")
    c = dict(
        s["context"], related_articles=[dict(article=a, id=alternatives[a]) for a in article_ids]
    )
    return dict(status="abstained", intent="search", answer=message, context=c)
