"""Assemble multi-session cases from a user-verified point file and public, paragraph-per-line texts."""

from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import random
import re

if __package__:
    from .score import check_sorted, compact, digest, has, keyed, read_jsonl
else:
    from score import check_sorted, compact, digest, has, keyed, read_jsonl

NUMBER = r"[〇零一二三四五六七八九十百千\d]+"
ARTICLE = re.compile(rf"^第{NUMBER}条(?:之{NUMBER})?")
HEADING = re.compile(rf"^第{NUMBER}[章节]")
OPEN = (
    "{}",
    "能不能帮忙调出{}，我想先看看目录",
    "先看下{}吧",
    "我手头要核的是{}，列个提纲",
    "换到{}",
    "请打开{}",
    "{}里大概讲什么？",
    "切到{}先了解一下这份",
    "麻烦把{}翻出来",
    "接下来看{}的目录和概况",
    "这次改看{}，帮我打开",
    "{}，给个概览",
    "调一下{}的目录",
    "改主意了，用{}这份",
    "等下，实际该看的是{}",
    "我想先浏览{}的章节",
)
ARTICLE_QUERY = (
    "{}原文",
    "把{}完整贴给我",
    "原件上{}怎么写的来着",
    "{}呢？",
    "查一查{}",
    "{}讲的啥？要原话",
    "请给出{}全文。",
    "这里的{}具体是怎么说的",
    "翻到{}让我看看原文",
    "{}，一字不改",
    "有{}吗？给我看原文",
    "我得引用{}，帮我摘出来",
    "诶，那{}是怎么写的呀",
    "{}",
)
ABSENT = (
    ("这份有写小程序申报的验证码有效几秒吗？", "验证码"),
    ("文件里的公众号每周几推送？找不到就说没写。", "公众号"),
    ("我还想知道文件提到的纸质副本快递费每件几元。", "快递"),
    ("查一嘴，这里规定了自助终端换纸的时间间隔吗？", "自助终端"),
    ("这份里写了办事大厅周六几点开门吗", "周六"),
    ("网上办的时候单个附件限多大？查不到不要推测。", "兆字节|MB|大小上限|文件大小"),
    ("这份写没写短信提醒每条怎么收费的？", "短信"),
    ("手机端上传照片要求的像素是多少乘多少？", "像素"),
    ("这份提到办事预约的放号时间了吗", "放号"),
    ("线上提交后，系统多久发一次催办短信？", "短信"),
    ("文中有规定现场停车能免费几个小时么？", "停车"),
    ("有没有写自助打印材料一页收多少钱？", "打印"),
    ("这份资料有没有交代登录密码至少要几位？", "密码"),
    ("文本里有写预约取号提前几天开放吗？", "取号"),
    ("这文件说自助机能接受哪几个面额的硬币吗", "硬币"),
    ("这份有没有明确在线排队超过几分钟自动取消？", "排队"),
)
CORRECT = (
    "刚才条号记反了，我要的是",
    "前面那条先不看，换成",
    "等会儿，其实想对的是",
    "不对，我刚说岔了，要查",
    "还是改看",
    "上一个条号作废，改成",
    "我改一下，就用",
)
REDIRECT = (
    "等下，我真正想核实的是这几个点。",
    "换个问题。",
    "刚没说准，重新问，",
    "慢着，前面问的先作废。",
    "说错了，我想问的是，",
    "我改一下问题，",
)
BACK = (
    "再翻回{}，",
    "回头查下之前的{}，",
    "重看{}，",
    "先回到{}吧，",
    "想接着聊刚才的{}，",
    "又得麻烦你翻回{}。",
)
COLD = (
    "第三条写的是什么？",
    "能看下这里的第二条吗？",
    "这份东西是哪天施行的？",
    "接着刚才的文件看一下第一条",
    "那份办法里说的期限多久？",
    "把上一件的目录展开",
)
RESET = (
    "清空上下文",
    "忘掉之前所有文件和提问",
    "重置对话",
    "清空会话记忆",
    "清掉前面的记忆，我要从头查",
    "忘掉前文",
)
ORDINAL = ("第一", "第二", "第三", "第四", "第五", "第六", "第七")


def source_records(source, items):
    by_title = defaultdict(list)
    for item in items:
        by_title[item["title"]].append(item)
    files = {p.stem: p for p in source.glob("*.txt")}
    if by_title.keys() != files.keys():
        raise ValueError(
            "Supply reviewed points for each text; titles must uniquely match the stems."
        )
    for title, path in sorted(files.items()):
        body = path.read_text(encoding="utf-8-sig")
        lines = [compact(x) for x in body.splitlines() if compact(x)]
        indexes = Counter(digest(line) for line in lines)
        text = {digest(line): line for line in lines}
        seen = set()
        reviewed = by_title[title]
        for record in reviewed:
            row = record["row"]
            if row in seen or indexes[row] != 1:
                raise ValueError(f"Non-unique gold paragraph in {title}")
            seen.add(row)
            values = record["values"]
            if len(values) not in (1, 3) or len(set(values)) != len(values):
                raise ValueError("Expected one or three distinct gold values")
            if any(not has(text[row], v) or has(record["question"], v) for v in values):
                raise ValueError(f"Leaked or invalid span in {title}")
        available = []
        for i, line in enumerate(lines):
            match = ARTICLE.match(line)
            if not match or digest(line) in seen or not 16 < len(line) < 130:
                continue
            if i + 1 < len(lines) and not (
                ARTICLE.match(lines[i + 1]) or HEADING.match(lines[i + 1])
            ):
                continue
            if indexes[digest(line)] != 1 or not line.endswith("。"):
                continue
            available.append(dict(article=match[0], row=digest(line), values=[line[match.end() :]]))
        yield dict(
            title=title,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            articles=available,
            absences=[q for q, test in ABSENT if not re.search(test, body)],
            reviewed=reviewed,
        )


def distribute(documents, count, rng):
    blocks = []
    for doc in documents:
        triples = [r for r in doc["reviewed"] if len(r["values"]) == 3]
        facts = [r for r in doc["reviewed"] if len(r["values"]) == 1]
        rng.shuffle(triples)
        rng.shuffle(facts)
        rng.shuffle(doc["articles"])
        rng.shuffle(doc["absences"])
        parts = max(1, (len(triples) + 5) // 6)
        if len(doc["articles"]) < 3 * parts or len(doc["absences"]) < parts:
            raise ValueError(f"Too few unique articles or missing topics in {doc['title']}")
        for i in range(parts):
            focus = triples[i::parts] + facts[i::parts]
            rng.shuffle(focus)
            blocks.append(
                dict(
                    doc=doc,
                    focus=focus,
                    articles=doc["articles"][3 * i : 3 * i + 3],
                    absent=doc["absences"][i],
                )
            )
    groups = [[] for _ in range(count)]
    rng.shuffle(blocks)
    for block in sorted(blocks, key=lambda x: -len(x["focus"])):
        choices = [g for g in groups if all(x["doc"]["title"] != block["doc"]["title"] for x in g)]
        rng.shuffle(choices)
        min(choices, key=lambda g: sum(5 + len(x["focus"]) for x in g)).append(block)
    for group in groups:
        if len(group) < 2 or len(group) > len(ORDINAL):
            raise ValueError("Choose a session count yielding 2–7 distinct documents per session")
        rng.shuffle(group)
    return groups


def book(title):
    return title if title.startswith("《") else f"《{title}》"


def session(group, sid, rng):
    turns, deferred = [], []

    def emit(doc, kind, q, tags, target=None):
        facts = [{"row": target["row"], "value": v} for v in target["values"]] if target else []
        n = len(turns) + 1
        turns.append(
            dict(
                id=f"{sid}-{n:02}",
                session=sid,
                turn=n,
                question=q,
                kind=kind,
                tags=tags,
                project=doc["title"] if doc else "",
                sha256=doc["sha256"] if doc else "",
                facts=facts,
            )
        )

    def article(doc, target, pre="", tags=()):
        if "correction" in tags:
            style = rng.choice(
                (
                    "{}原文",
                    "{}全文",
                    "{}，整条摘出来",
                    "{}，给我看整条",
                    "{}的原话",
                    "{}，引用原文。",
                    "{}，照原文给我",
                )
            )
        else:
            style = rng.choice(ARTICLE_QUERY) if not pre else rng.choice(ARTICLE_QUERY[:7])
        emit(doc, "article", pre + style.format(target["article"]), list(tags), target)

    def focus(doc, record, correction=False, resuming=False):
        triple = len(record["values"]) == 3
        tags = ["context"]
        if triple:
            tags.append("shared")
        if resuming:
            tags.append("after_return")
        prefix = ""
        if correction:
            tags.append("redirect")
            prefix = rng.choice(REDIRECT)
        if rng.random() < 0.28 and record["article"] not in record["question"]:
            prefix += rng.choice(("看{}，", "按{}来，", "定位到{}，")).format(record["article"])
            tags.append("hint")
        elif record["article"] not in record["question"]:
            tags.append("unhinted")
        emit(doc, "triple" if triple else "fact", prefix + record["question"], tags, record)

    def resume(remaining, previous):
        options = [pair for pair in remaining if pair[1]["doc"] != previous]
        if not options:
            return False
        i, b = rng.choice(options)
        remaining.remove((i, b))
        doc = b["doc"]
        title = doc["title"]
        mode = rng.randrange(3)
        if mode == 0:
            back = f"按文件第一次出现的顺序，回到这次对话{ORDINAL[i]}份文件，"
            tag = "ordinal"
        elif mode == 1 and len(title) > 8:
            anchor = title.strip("《》")[: max(6, len(title) // 2)].rstrip("（")
            if sum(anchor in x["doc"]["title"] for x in group) == 1:
                back = f"前面那份标题以「{anchor}」开头的，"
                tag = "partial"
            else:
                back, tag = rng.choice(BACK).format(book(title)), "explicit"
        else:
            back, tag = rng.choice(BACK).format(book(title)), "explicit"
        article(doc, b["articles"][2], back, ("return", tag))
        for record in b["later"]:
            focus(doc, record, resuming=True)
        return doc

    if rng.random() < 0.72:
        emit(None, "ambiguous", rng.choice(COLD), ["cold"])
    last = None
    for i, block in enumerate(group):
        if i >= 2 and rng.random() < 0.65:
            last = resume(deferred, last) or last
        doc = block["doc"]
        title = doc["title"]
        init = ["switch"] if i else ["first"]
        if rng.random() < 0.42:
            emit(doc, "open", title, init + ["filename"])
        else:
            style = rng.choice(OPEN[1:] if i else OPEN[1:4] + OPEN[5:7] + OPEN[8:9] + OPEN[11:13])
            if style in OPEN[13:15]:
                init.append("switch_correction")
            emit(doc, "open", style.format(book(title)), init + ["natural"])
        cut = rng.randint(0, min(2, len(block["focus"])))
        block["later"] = block["focus"][:cut]
        now = block["focus"][cut:]
        first, second, _ = block["articles"]
        sequence = ["read", "missing", *now]
        rng.shuffle(sequence)
        for event in sequence:
            if event == "read":
                article(doc, first, tags=("context", "direct"))
                if rng.random() < 0.63:
                    article(doc, second, rng.choice(CORRECT), ("context", "correction"))
                else:
                    article(doc, second, tags=("context", "followup"))
            elif event == "missing":
                asked = {x["question"] for x in turns}
                candidate = next(q for q in [block["absent"], *doc["absences"]] if q not in asked)
                emit(doc, "missing", candidate, ["context", "unsupported"])
            else:
                focus(
                    doc,
                    event,
                    correction=rng.random() < 0.2
                    and turns[-1]["kind"] in ("fact", "triple", "article"),
                )
        deferred.append((i, block))
        last = doc
    while deferred:
        last = resume(deferred, last)
        if not last:
            raise RuntimeError("Return target equals current document")
    emit(None, "clear", rng.choice(RESET), ["reset"])
    emit(None, "ambiguous", rng.choice(COLD[:3] + COLD[-2:]), ["post_reset"])
    return turns


def generate(source, records, count=24, seed=369871):
    rng = random.Random(seed)
    groups = distribute(source_records(source, records), count, rng)
    cases = [q for i, g in enumerate(groups, 1) for q in session(g, f"S{i:02}", rng)]
    check_sorted(keyed(cases))
    return cases


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("points", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--sessions", type=int, default=24)
    parser.add_argument("--seed", type=int, default=369871)
    args = parser.parse_args()
    cases = generate(args.source, read_jsonl(args.points), args.sessions, args.seed)
    with args.output.open("w", encoding="utf8", newline="\n") as out:
        for case in cases:
            out.write(json.dumps(case, ensure_ascii=False) + "\n")
    print(len(cases), dict(Counter(x["kind"] for x in cases)))
    print(dict(Counter(x["session"] for x in cases)))
    print(hashlib.sha256(args.output.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
