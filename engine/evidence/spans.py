"Follow-up variant. Keep the model transaction and immutable anchor unchanged.\nExpand to a bounded operative clause by reversible, source-local transformations."

import re

from engine.documents.articles import START_ART
from engine.models.settings import require

STRONG = "；;。！？!?\n"

PAREN = {"（": "）", "(": ")", "《": "》", "“": "”", "【": "】", "「": "」"}


def boundaries(text):
    stack = []
    for n, c in enumerate(text):
        if c in PAREN and PAREN[c] in text[n + 1 :]:
            stack.append(PAREN[c])
        elif stack and c == stack[-1]:
            stack.pop()
        elif not stack and c in STRONG + "，,":
            if (
                c in "，,"
                and n
                and text[n - 1].isdigit()
                and re.match(r"\d{3}(?!\d)", text[n + 1 :])
            ):
                continue
            yield n, c


def operative(text, a, b, limit=80):
    require(0 <= a < b <= len(text), "原始摘录越界")
    marks = list(boundaries(text))
    prefix = START_ART.match(text)
    lo = prefix.end() if prefix and prefix.end() <= a else 0
    before = [i for i, c in marks if lo <= i < a]
    after = [i for i, c in marks if i >= b]
    left = before[-1] + 1 if before else lo
    right = after[0] if after else len(text)
    # Preserve original spans if a clause exceeds the reading budget. Never
    # cut a word, append constructed prose or stitch separate sentences.
    if right - left > limit:
        return a, b
    if before and text[before[-1]] not in STRONG:
        pre = before[-2] + 1 if len(before) > 1 else lo
        qualifier = text[pre : left - 1].strip()
        governing = bool(
            re.search(
                r"(?:的|时|后|前|内|外|情况下|期间|之日起|为限|之日|除外|者|之中)$", qualifier
            )
            or re.match(r"若|当|对|自|如|经|因|按照|除|凡|依照|未|在", qualifier)
        )
        # Independent list elements and competing entitlements must not be merged.
        if governing and right - pre <= limit and not re.search(r"(?:分别|依次)", qualifier):
            left = pre
    if after and text[after[0]] not in STRONG:
        end = after[1] if len(after) > 1 else len(text)
        tail = text[right + 1 : end].strip()
        if end - left <= limit and re.match("但是|但|除非|否则|且|并应当|并向|不得|但书", tail):
            right = end
    while left < a and text[left].isspace():
        left += 1
    while right > b and text[right - 1].isspace():
        right -= 1
    if not left <= a < b <= right or right - left > limit:
        return a, b
    return left, right


def extend(s, rt, patch):
    # Only grow successful extractions for the questions in this pass.
    for i in s["pending"]:
        if i not in patch["bound"]:
            continue
        d, a, b = patch["bound"][i]
        left, right = operative(d["text"], a, b)
        require(left <= a < b <= right, "定位变化")
        patch["bound"][i] = (d, left, right)
        rt.context.task.log(
            "原文边界", f"第{i + 1}项 · {d['locator']} · 核心 {a}–{b} · 交付 {left}–{right}"
        )
    return patch
