"""Build a local document snapshot for the workbench without a benchmark cache."""

from __future__ import annotations

from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys
import unicodedata
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from training.bio import decode, labels_for, viterbi
from zhangheng.ingest import MAX_BYTES
from zhangheng.search import risky
from zhangheng.store import Store

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCE = ROOT / "examples" / "documents"
if str(ROOT / "engine") not in sys.path:
    sys.path.insert(0, str(ROOT / "engine"))

import docx6


def source_files(source=None):
    """Only import regular files in the specified directory, never subdirectories."""
    root = Path(source) if source is not None else DEFAULT_SOURCE
    if root.is_symlink():
        raise ValueError("请选择原始文件或目录，不能使用符号链接")
    if not root.exists():
        raise FileNotFoundError(root)
    items = root.iterdir() if root.is_dir() else [root]
    files = sorted(
        (
            p
            for p in items
            if not p.name.startswith((".", "~$"))
            and p.suffix.lower() in {".txt", ".docx"}
            and not p.is_symlink()
            and p.is_file()
        ),
        key=lambda p: (p.name.casefold(), p.name),
    )
    if not files:
        raise ValueError("请选择含 UTF-8 TXT 或 DOCX 的目录，或直接指定一个文件")
    return files


def _text_rows(raw):
    """A TXT paragraph is a physical line. Consecutive equal-width TSV rows form a table."""
    text = raw.decode("utf-8-sig")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", text):
        raise ValueError("文本含非法控制字符")
    if max(text.count("\n"), text.count("\r")) > 40_000:
        raise ValueError("文本行数超过上限")
    lines = text.splitlines()
    rows = []

    def append(value, paragraph, cell=None):
        for start, part in docx6.split(docx6.clean(value)):
            rows.append(
                dict(
                    line=len(rows) + 1,
                    p=paragraph,
                    start=start,
                    end=start + len(part),
                    text=part,
                    cell=cell,
                    style="",
                    outline=0,
                    center=False,
                    bold=False,
                    number="",
                    toc=False,
                    breaks_before=0,
                    tab="\t" in value,
                )
            )
            if len(rows) > 40_000:
                raise ValueError("分块数量超过上限")

    i = table = 0
    while i < len(lines):
        tabs = lines[i].count("\t")
        j = i + 1
        while tabs and j < len(lines) and lines[j].count("\t") == tabs and lines[j].strip():
            j += 1
        if j == i + 1 or not lines[i].strip():
            append(lines[i], i + 1)
            i += 1
            continue
        if tabs >= 256:
            raise ValueError("表格超过 256 列")
        table += 1
        for row, line in enumerate(lines[i:j], 1):
            for col, value in enumerate(line.split("\t"), 1):
                append(value, i + row, [table, row, col, 1, row])
        i = j
    return rows


def _spans(offsets, logits, labels):
    """Decode a whole paragraph after stitching adjacent tokenizer windows."""
    tags = viterbi(logits, labels)
    spans = decode(offsets, tags, labels)
    confidences = []
    for tag, scores in zip(tags, logits, strict=True):
        if labels[tag] == "O":
            continue
        if labels[tag].startswith("B-"):
            confidences.append([])
        peak = max(scores)
        prob = math.exp(scores[tag] - peak) / sum(math.exp(v - peak) for v in scores)
        confidences[-1].append(prob)
    return [
        (kind, a, b, sum(ps) / len(ps)) for (a, b, kind), ps in zip(spans, confidences, strict=True)
    ]


class LocalBIO:
    """Optional local HF token classifier. No download, remote code or pickle weights."""

    def __init__(self, path, task):
        path = Path(path)
        if not path.is_dir():
            raise ValueError(f"找不到 {task} 模型目录 {path}")
        try:
            import torch
            from transformers import AutoModelForTokenClassification, AutoTokenizer
        except ImportError as exc:
            raise RuntimeError("启用 BIO 需要安装 torch、transformers 和 safetensors") from exc
        local = dict(local_files_only=True, trust_remote_code=False)
        self.tokenizer = AutoTokenizer.from_pretrained(path, use_fast=True, **local)
        if not self.tokenizer.is_fast:
            raise ValueError("BIO 模型需要支持字符偏移的快速分词器")
        model, info = AutoModelForTokenClassification.from_pretrained(
            path, use_safetensors=True, output_loading_info=True, **local
        )
        if info.get("missing_keys") or info.get("mismatched_keys"):
            raise ValueError("模型参数不完整，不能使用随机初始化的分类头")
        self.model = model.eval()
        config = self.model.config
        self.labels = [config.id2label[i] for i in range(config.num_labels)]
        if sorted(self.labels) != sorted(labels_for(task)):
            raise ValueError(f"模型的 BIO 标签与 {task} 任务不匹配")
        self.limit = min(config.max_position_embeddings, self.tokenizer.model_max_length, 512)
        self.task = task
        self.torch = torch

    def annotate(self, rows):
        # Ignore special tokens by offset. Decode across windows to preserve I- transitions.
        for i in range(0, len(rows), 16):
            batch = rows[i : i + 16]
            encoded = self.tokenizer(
                [r["text"] for r in batch],
                padding=True,
                truncation=True,
                max_length=self.limit,
                return_offsets_mapping=True,
                return_overflowing_tokens=True,
                return_tensors="pt",
            )
            offsets = encoded.pop("offset_mapping").tolist()
            mapping = encoded.pop("overflow_to_sample_mapping").tolist()
            seqs = [([], []) for _ in batch]
            with self.torch.inference_mode():
                predictions = self.model(**encoded).logits.tolist()
            for owner, window, scores in zip(mapping, offsets, predictions, strict=True):
                for (a, b), score in zip(window, scores, strict=True):
                    if a < b:
                        seqs[owner][0].append((a, b))
                        seqs[owner][1].append(score)
            for record, (coords, logits) in zip(batch, seqs, strict=True):
                spans = _spans(coords, logits, self.labels)
                if self.task == "structure":
                    record["bio"] = spans
                else:
                    record["ner"] = [span[:3] for span in spans]


def _document(file, structure, entity):
    import tree6

    title = docx6.clean(unicodedata.normalize("NFC", file.stem))
    if not title or risky(title) or any(ord(c) < 32 for c in file.name):
        raise ValueError("请使用普通文档标题作为文件名")
    with file.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if not 0 < len(raw) <= MAX_BYTES:
        raise ValueError("文件为空或超过 32 MiB")
    word = file.suffix.lower() == ".docx"
    rows = docx6.parse(raw) if word else _text_rows(raw)
    if not rows or len(rows) > 40_000:
        raise ValueError("没有可用正文或分块数量超限")
    if structure:
        structure.annotate(rows)
    tree6.build(dict(rows=rows), mode="bio" if structure else "style")
    if entity:
        entity.annotate([r for r in rows if r["safe"]])
    digest = sha256(raw).hexdigest()
    key = sha256(file.name.encode("utf-8") + b"\0" + digest.encode("ascii")).hexdigest()
    project = title if len(title) <= 40 else title[:29] + "·" + key[:10]
    info = dict(
        id="D" + key[:24],
        title=title,
        project=project,
        raw_sha256=digest,
        group="本地 Word" if word else "本地文本",
        filename=file.name,
        url="",
    )
    return info, rows


def _chunks(title, rows):
    """Emit only literal leaf text. Higher-level context stays in searchable metadata."""
    payload = []
    for r in rows:
        if not r["safe"]:
            continue
        r["path"] = [n for n in r["path"] if rows[n - 1]["safe"]]
        r["path_labels"] = [rows[n - 1]["label"] for n in r["path"]]
        heads = [rows[n - 1]["text"][:48] for n in r["headers"] if rows[n - 1]["safe"]]
        path = " / ".join(dict.fromkeys([title, *r["path_labels"], *heads]))
        meta = dict(
            original_title=path[:512],
            locator=f"第{r['line']}行",
            kind="table" if r["cell"] else "article" if r["article"] else "text",
        )
        payload.append(json.dumps(dict(content=r["text"], metadata=meta), ensure_ascii=False))
    if not payload:
        raise ValueError("无可用正文，目录、页码和风险片段不进入索引")
    return "\n".join(payload).encode("utf-8")


def _mount(idx, records):
    """Map per-source logical lines to actual SQLite IDs, including sparse IDs."""
    keys = {}
    idx.meta = {}
    for d in idx.docs:
        key = (d["source"], int(d["locator"][1:-1]))
        row = records[key]
        if row["text"] != d["text"] or key in keys:
            raise ValueError("无法将索引唯一绑定到原件")
        keys[key] = d["id"]
        idx.meta[d["id"]] = row
    idx.omitted_structural = len(records) - len(idx.meta)
    if idx.omitted_structural != idx.quarantined:
        raise ValueError("索引与文档清单不匹配，请使用新的数据库")
    idx.outline.articles.clear()
    for d in idx.docs:
        uid, source = d["id"], d["source"]
        row = idx.meta[uid]
        groups = {
            "path": row["path"],
            "table": row["headers"],
            "xref": row["refs"],
            "lead": row["context"],
        }
        row["links"] = {
            g: [x for n in ns if (x := keys.get((source, n))) and x != uid]
            for g, ns in groups.items()
        }
        row["links"]["children"] = []
        if parent := keys.get((source, row["parent"])):
            idx.meta[parent]["links"]["children"].append(uid)
        article = row["article"]
        path = row["path_labels"]
        idx.outline.by_id[uid] = (" / ".join(path[:-1] if article else path), article)
        if article:
            idx.outline.articles[d["project"], article].append(d)


def library(db, source=None, *, structure_model=None, entity_model=None, dense_path=""):
    """Return Store and the very same Index instance the Agent will use in this process."""
    import context61
    from fast_index import accelerate
    from structure57 import Outline

    files = source_files(source)
    structure = LocalBIO(structure_model, "structure") if structure_model else None
    entity = LocalBIO(entity_model, "condition") if entity_model else None
    store = Store(db, seed=False)
    if store.versions():
        raise ValueError("每次构建文库请使用新的数据库，避免历史原件与当前文件混用")
    records, catalog, seen = {}, [], set()
    for file in files:
        try:
            info, rows = _document(file, structure, entity)
            title = unicodedata.normalize("NFKC", info["title"]).casefold()
            if title in seen:
                raise ValueError("文件标题重复，请先重命名")
            seen.add(title)
            name = info["id"] + ".jsonl"
            result = store.ingest(name, _chunks(info["title"], rows), info["project"])
            catalog.append(dict(info, source=name, count=result["count"]))
            records.update({(name, r["line"]): r for r in rows if r["safe"]})
        except (ValueError, BadZipFile, ParseError, KeyError) as exc:
            raise ValueError(f"{file.name} 无法导入，{exc}") from exc
    idx = store.index(dense_path)
    idx.catalog = catalog
    idx.names = {row["project"]: row["title"] for row in catalog}
    idx.lookup = {x["id"]: x for x in idx.docs}
    idx.outline = Outline(idx)
    _mount(idx, records)
    accelerate(idx)
    context61.prepare(idx)
    return store, idx
