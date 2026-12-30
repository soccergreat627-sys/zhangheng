"Conditional recovery, using one graph and one immutable document scope per turn."

import re

import agent57 as base
import agent512 as prior
import memory59
from agent511 import Work
from quick510 import partition
from routing511 import narrow
from service510 import publish
from structure57 import BOUND, TURN, history_frames, identify_names, number


def remember(s, rt):
    task = rt.context.task
    history, turn = history_frames(rt.context.store, s["sid"], task.index.revision)
    q = s["question"]
    names, rest, unknown = identify_names(q, task.index)
    visited = list(dict.fromkeys(x["project"] for x in history))
    # Resolve an ordinal of the conversation, independent of the user's noun for the item.
    ref = re.search(
        r"(?:回|换|切|转|看|翻|说)(?:到|回|下|一下|最初的|之前的)?第([一二三四五六七八九十\d]+)(?:个|份|篇|部)",
        rest,
    )
    if ref and not names and not unknown and not TURN.search(q):
        ordinal = number(ref[1])
        if 1 <= ordinal <= len(visited):
            to = visited[ordinal - 1]
            anchor = next(x for x in reversed(history) if x["project"] == to)
            task.log("会话定位", f"按文件首次出现顺序，定位第 {ordinal} 份 · {to}")
            return narrow(anchor, rest, turn, history[-1])
    chosen = prior.remember(s, rt)
    if len(visited) < 2 or names or unknown or TURN.search(rest) or BOUND.search(rest):
        return chosen
    if chosen["context"].get("origin") == "clear":
        return chosen
    if not re.search(r"^[好那嗯行，, ]{0,4}(?:[再先]?[回切转翻换]|说回|接回|继续聊|接着说)", rest):
        return chosen
    if re.match("(?:换成|换个问题|回头再|换一种)", rest):
        return chosen
    # For a return cue, avoid carrying forward the last quotation based solely on topical overlap.
    if re.search(
        r"那份|那篇|前一[个份部]|另[一个]份|另外那|换回|切回|回到|原来那|之前那|说回", rest
    ):
        if (
            chosen.get("status") == "clarify"
            and len(visited) == 2
            and not memory59.FIRST.search(rest)
        ):
            old = next(
                frame for frame in reversed(history) if frame["project"] != history[-1]["project"]
            )
            task.log("会话定位", f"回查前一文件 · {old['project']}")
            return narrow(old, rest, turn, history[-1])
        if chosen.get("status") == "clarify":
            chosen["context"]["origin"] = "uncertain"
    return chosen


def validate(s, rt):
    result = prior.validate(s, rt)
    if not s["context"].get("flexible"):
        return result
    flags = result.get("flags", s.get("flags", {}))
    hits = result.get("bound", s.get("bound", {}))
    if not hits and "missing" not in flags.values() and rt.context.task.calls == 1:
        result["pending"] = [0]
    return result


__all__ = ["Work", "base", "partition", "publish"]
