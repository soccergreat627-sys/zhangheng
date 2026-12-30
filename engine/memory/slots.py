"Conversation-local frames. Preserve user-supplied axes and strip superseded restrictions."

import re

from engine.evidence.obligations import INTERROGATIVE, demands
from engine.memory.units import NUM, UNIT

REVISE = re.compile(
    r"改[问为成看用查按口掉到]|换[成个作看问到]|实际[是为]|其实|应(?:该)?是|说反|弄反|搞混|弄混|(?:填|看|弄|写|念|问|说|报|选|记|打|讲|算|读|搞|输|听|理解)错|不对|更正|修正|而是|(?<!要)不要(?!求)|(?<!是)不是(?=[^，,。？！]{1,35}(?:而是|改为|换成|，我是说|，改|，而是|，应为))|别算|不算|不问|不看|重新(?=问|说|算|看|查|比较|核对|选择)|纠正|刚才错"
)

RESUME = re.compile(
    "照旧|一样|同样|同一|还是|沿用|原[来顺]|刚才|依旧|照[上前刚]|也[要查按]|再[报说来]|上述|不变|其余|依次|这[几一二三四两](?:项|个|档|类|种|笔|列)|[那这](?:[一二三四两几])?(?:项|种|列|档|笔|个数)|呢[？?]?$"
)

QUESTION = re.compile(
    INTERROGATIVE.pattern
    + r"|哪|[能可该要行]不|[^\s]不$|何人|何种|哪个|多大|何处|何日|多远|多高|多重|多少|多久|归哪|何部门|要不要|咋|有无|行不行"
)


def corrected(text):
    t = text.strip(" ?？。，,")
    # Preserve the subject before "不是" but remove only a syntactically abandoned branch.
    t = re.sub(
        r"(?:(?<!是)并?不是|不要再?看|不看|不问|别按|不用|不再按)[^；;？！?。]{1,38}?(?:而是|改为|换成|应该是|改成|改问|[，,](?=我是说|改|换|应为|而是))",
        "，",
        t,
    )
    t = re.sub(
        r"^(?:我|哎|啊|刚才|我刚才|这次|上一轮|刚刚|抱歉|这个|那个|前面){0,3}(?:[一-鿿]{0,8}?(?:错了|说反了|弄混了|搞混了|不对了)|不对)[。 ，,！!：:]*",
        "",
        t,
    )
    t = re.sub(
        r"^[，, ]*(?:更正为?|改成|改看|改为|改问|换成|其实是|而是|应该是|我是说)[，, ]*", "", t
    )
    return t.strip(" ，,") or text


def fields(text, plan):
    # Keep retrieval probes separate from independently requested answer positions.
    clauses = [x.strip(" ，、,。!?？：:") for x in re.split("[。；;！!?？\\n，,]", text)]
    slots = []
    for j, c in enumerate(clauses):
        if not c or re.search("(?:那|这|上|前)一?(?:份|部|个文件|本)(?:里|中)?$", c):
            continue
        if "、" in c:
            actions = c.split("、")
            if all(
                QUESTION.search(x) or re.search("是否|能否|可否|是不是|有无|能不能", x)
                for x in actions
            ):
                slots.extend(actions)
                continue
        split = re.search(
            "分别|各自|依次|各(?=是|有|为|需|要|几|多少|多长|占|给|按|谁|限|多久|哪|怎么)", c
        )
        if split:
            head = c[: split.start()]
            if "、" not in head and j and "、" in clauses[j - 1] and len(head) < 16:
                head = clauses[j - 1]
            parts = head.split("、")
            if len(parts) == 1:
                parts = re.split(r"以及|和|与|及(?!以上|以下)", head)
            elif "和" in parts[-1] and not re.search("一起|合并|同时|合计|一起", parts[-1]):
                parts = parts[:-1] + parts[-1].split("和")
            if 2 <= len(parts) <= 6 and all(len(x) > 0 for x in parts):
                # Lists of raw numbers often elide a shared unit.
                match = re.search("(" + UNIT + ")$", head)
                for x in parts:
                    unit = match[0] if match and re.fullmatch(NUM, x) else ""
                    slots.append(x + unit + c[split.start() :])
                continue
        if (
            QUESTION.search(c) or (c.endswith("呢") and not re.search("的话|要是|如果.*的呢", c))
        ) and not re.match("(?:不管|无论|不问|不考虑|不论)", c):
            slots.append(c)
    nominal = demands(plan)
    if len(slots) < 2 and len(nominal) >= 2 and not REVISE.search(text):
        slots = [x for x in nominal if not re.search("那(?:一)?份$", x)]
    return list(dict.fromkeys(slots))[:8]
