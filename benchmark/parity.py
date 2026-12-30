"""Offline behavioral snapshot. This measures change, not answer quality."""

from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from benchmark.cases import OFFLINE
from launch import application

GOLDEN = Path(__file__).with_name("navigation.sha256")


def build_navigation_corpus(folder):
    titles = []
    for i, place in enumerate(["岚桥", "岚海", "岚原"]):
        for year in [2022, 2025]:
            title = f"{place}市{year}年研学活动管理办法"
            titles.append(title)
            text = (
                f"第一章 范围\n第一条 适用于{place}市组织的研学。\n第二条 参加人员须登记。\n"
                f"第二章 办理\n第三条 领队须提前{i + 2}个工作日提交名单。\n"
                f"第四条 当地研学每人资助{(year - 2000) * 5 + i}元。\n第五条 跨市研学需核对人数。\n"
                f"第六条 遇暴雨取消。\n第三章 附则\n第七条 本办法于{year}年生效。"
            )
            (folder / (title + ".txt")).write_text(text, encoding="utf8", newline="\n")
    long_session = [
        titles[0],
        "然后帮我找下第四条",
        "下一条呢",
        "我刚说错了，我要的是2025年的",
        "第四条原文",
        "不是岚桥，换成岚海的",
        "切回第1轮",
        "第三条",
        "先不问了",
        "研学活动管理办法",
        "岚原市",
        "2025年",
        "换成2022年吧",
        "我说的是岚桥那个",
        "读下第二条",
        "清空上下文",
        "上一条",
        "先打开《" + titles[-1] + "》看看",
        "以后就叫它北本",
        "打开北本",
        "回到第一轮",
    ]
    for name in titles:
        long_session.extend(
            [
                name,
                "第二条原文",
                "第三条",
                "再下一条",
                "上一条原文",
                "第五条原文",
                "不是这条，我要第四条",
                "上一份的第三条呢",
                "下一条原文",
                "刚才那份叫什么",
            ]
        )
    backtrack = ["打开《" + x + "》.txt" for x in reversed(titles)]
    backtrack.extend(["你好", "打开岚桥市", "2025年的", "切回第2轮", "第二条原文", "清除上下文"])
    return [long_session, backtrack]


def observe(agent, question, sid):
    try:
        answer = agent.ask(question, session_id=sid)
    except RuntimeError as exc:
        if type(exc).__name__ != "GLMError" or "本地阅览模式" not in str(exc):
            raise
        return [question, "requires_model"]
    if answer["model_calls"]:
        raise RuntimeError("只允许离线回放")
    return [
        question,
        answer["status"],
        answer["intent"],
        answer["projects"],
        answer["answer"],
        [[r["id"], r["project"], r["locator"], r["text"]] for r in answer["citations"]],
    ]


def observations():
    with TemporaryDirectory(prefix="navigation-") as tmp:
        root = Path(tmp)
        synthetic = build_navigation_corpus(root)
        demo = [[case.question for case in turns] for turns in OFFLINE.values()]
        for source, groups in [(None, demo), (root, synthetic)]:
            with application(temporary=True, source=source) as srv:
                for session in groups:
                    sid = uuid4().hex
                    for q in session:
                        yield observe(srv.agent, q, sid)


def fingerprint(row):
    payload = json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode()
    return sha256(payload).hexdigest()


def main():
    expected = GOLDEN.read_text(encoding="ascii").splitlines()
    observed = list(observations())
    if len(observed) != len(expected):
        raise ValueError("轮数不同，无法逐轮核对")
    changes = [
        (i, r[0]) for i, (r, sha) in enumerate(zip(observed, expected), 1) if fingerprint(r) != sha
    ]
    print(
        json.dumps(
            {
                "turns": len(observed),
                "outcomes": Counter(row[1] for row in observed),
                "changed": changes,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return int(bool(changes))


if __name__ == "__main__":
    raise SystemExit(main())
