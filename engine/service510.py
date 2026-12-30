"""Resolve repeated requests and guard against unsupported answers."""

import re

import agent59 as earlier
import agent510 as full
import memory59
from src.rag.workflow import halt
from structure57 import TURN


def remember(s, rt):
    text = s["question"].strip()
    if TURN.search(text) and re.fullmatch(
        r"(?:请|帮我)?(?:再答|重答|重查|重新回答|再问|再查|重问)(?:一下|一次)?第.{1,6}(?:问|轮|个问题)[？?。]?",
        text,
    ):
        result = memory59.remember(s, rt)
        if not result.get("status"):
            result["context"]["replay_focus"] = True
        return result
    return full.remember(s, rt)


def publish(s, rt):
    if s["context"].get("flexible") and not s["bound"] and "missing" in s["flags"].values():
        return halt("所选材料没有足够直接依据覆盖全部问题，请核对条件或补充材料。", intent="search")
    return earlier.publish(s, rt)
