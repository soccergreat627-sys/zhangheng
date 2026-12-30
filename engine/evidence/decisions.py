"""Resolve repeated requests and guard against unsupported answers."""

import re

from engine.documents.articles import TURN
from engine.graph.publishing import publish as assemble_answer
from engine.graph.state import halt
from engine.memory import references
from engine.memory.topics import remember as match_topic


def remember(s, rt):
    text = s["question"].strip()
    if TURN.search(text) and re.fullmatch(
        r"(?:请|帮我)?(?:再答|重答|重查|重新回答|再问|再查|重问)(?:一下|一次)?第.{1,6}(?:问|轮|个问题)[？?。]?",
        text,
    ):
        result = references.remember(s, rt)
        if not result.get("status"):
            result["context"]["replay_focus"] = True
        return result
    return match_topic(s, rt)


def publish(s, rt):
    if s["context"].get("flexible") and not s["bound"] and "missing" in s["flags"].values():
        return halt("所选材料没有足够直接依据覆盖全部问题，请核对条件或补充材料。", intent="search")
    return assemble_answer(s, rt)
