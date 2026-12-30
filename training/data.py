"""Document-disjoint JSONL reader and deliberately tiny, fictional fixtures."""

import json
import unicodedata
from pathlib import Path

from .bio import check_spans


def sample_spans(doc, text, labels):
    spans = []
    for term, kind in labels:
        start = text.index(term)
        spans.append([start, start + len(term), kind])
    return {"doc": doc, "text": text, "spans": spans}


def examples(task):
    """Plumbing check only. The examples are not a benchmark or a trained release."""
    if task == "structure":
        rows = [
            sample_spans(
                "st-1",
                "第一章 资料借阅 .... 3",
                [("第一章", "NUMBER"), ("资料借阅", "TITLE"), ("3", "PAGE")],
            ),
            sample_spans("st-1", "申请人应登记后领取。", []),
            sample_spans(
                "st-2",
                "第六章　设备核验  25",
                [("第六章", "NUMBER"), ("设备核验", "TITLE"), ("25", "PAGE")],
            ),
            sample_spans(
                "st-3",
                "第二节 服务范围 7",
                [("第二节", "NUMBER"), ("服务范围", "TITLE"), ("7", "PAGE")],
            ),
            sample_spans("st-4", "第三章 合作程序", [("第三章", "NUMBER"), ("合作程序", "TITLE")]),
        ]
    elif task == "condition":
        rows = [
            sample_spans(
                "ne-1",
                "申请人应在十日内缴纳五十元。",
                [("申请人", "SUBJECT"), ("十日内", "TIME"), ("五十元", "MONEY")],
            ),
            sample_spans(
                "ne-2",
                "审核通过后开放，临时检修除外。",
                [("审核通过后", "CONDITION"), ("临时检修除外", "EXCEPTION")],
            ),
            sample_spans("ne-2", "附件另行公布。", []),
            sample_spans(
                "ne-3", "志愿者须在一周内反馈。", [("志愿者", "SUBJECT"), ("一周内", "TIME")]
            ),
            sample_spans(
                "ne-4", "承办方支付一百元。", [("承办方", "SUBJECT"), ("一百元", "MONEY")]
            ),
        ]
    elif task == "rank":
        cases = [
            ("申请期限多久", "自收到通知起七日内提出申请。", "审核结果公示三日。"),
            ("保证金交多少", "设备借用保证金为二十元。", "逾期归还需支付五元。"),
            ("谁来核验", "核验工作由设备组负责。", "中心负责保管。"),
            ("展台何时开放", "展台周一开放。", "展台周日维修。"),
            ("退费需要带什么", "退费须携带收据。", "退费办理地点在二楼。"),
        ]
        rows = []
        for i, (question, yes, no) in enumerate(cases):
            pair = [{"text": yes, "label": 1}, {"text": no, "label": 0}]
            rows.append(
                {"doc": f"ce-{i}", "query": question, "candidates": pair[::-1] if i % 2 else pair}
            )
    else:
        raise ValueError("unknown task")
    return {"train": rows[:3], "dev": rows[3:4], "test": rows[4:]}


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("expected a non-empty string")
    return "".join(unicodedata.normalize("NFKC", value).casefold().split())


def validate(splits, task):
    """Fail before fitting on any cross-split source or normalized example reuse."""
    documents, texts = {}, {}
    for split in ("train", "dev", "test"):
        rows = splits[split]
        if not rows:
            raise ValueError(f"empty split: {split}")
        for i, row in enumerate(rows):
            try:
                doc = _text(row["doc"])
                if documents.setdefault(doc, split) != split:
                    raise ValueError("document appears in more than one split")
                content = _text(row["query"] if task == "rank" else row["text"])
                if texts.setdefault(content, split) != split:
                    raise ValueError("text or query appears in more than one split")
                if task == "rank":
                    pool = row["candidates"]
                    if not isinstance(pool, list) or not 2 <= len(pool) <= 64:
                        raise ValueError("rank pool must have 2 to 64 candidates")
                    if any(type(x["label"]) is not int for x in pool) or {
                        x["label"] for x in pool
                    } != {0, 1}:
                        raise ValueError("provide both a positive and a negative passage")
                    if len({_text(x["text"]) for x in pool}) != len(pool):
                        raise ValueError("duplicate candidate")
                else:
                    check_spans(row["text"], row["spans"], task)
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"{split} example {i + 1}: {exc}") from exc
    return splits


def read_data(path, task):
    if path is None:
        return validate(examples(task), task)
    data = {}
    for split in ("train", "dev", "test"):
        source = Path(path) / f"{split}.jsonl"
        data[split] = [
            json.loads(line)
            for line in source.read_text(encoding="utf-8-sig").splitlines()
            if line.strip()
        ]
    return validate(data, task)
