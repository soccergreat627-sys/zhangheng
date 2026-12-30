"""Build a local document snapshot for the workbench without a benchmark cache."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from hashlib import sha256
from pathlib import Path
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from training.bio import decode, labels_for, viterbi
from zhangheng.cache import FORMAT, Cache, key_for, model_key
from zhangheng.ingest import MAX_BYTES
from zhangheng.search import risky
from zhangheng.store import Store

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCE = ROOT / "examples" / "documents"

from engine.documents import word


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
            and p.suffix.lower() in {".txt", ".docx", ".pdf"}
            and not p.is_symlink()
            and p.is_file()
        ),
        key=lambda p: (p.name.casefold(), p.name),
    )
    if not files:
        raise ValueError("请选择含 UTF-8 TXT、DOCX 或文字版 PDF 的目录，或直接指定一个文件")
    return files


def _append(rows, value, paragraph, cell=None, **coords):
    for start, part in word.split(word.clean(value)):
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
                breaks_before=coords.get("pdf_page", 1) - 1,
                tab="\t" in value,
                **coords,
            )
        )
        if len(rows) > 40_000:
            raise ValueError("分块数量超过上限")


def _pdf_rows(raw):
    from zhangheng.pdf import extract_pages

    rows = []
    paragraph = 0
    for page, text in enumerate(extract_pages(raw), 1):
        for line, value in enumerate(text.splitlines(), 1):
            paragraph += 1
            if paragraph > 40_000 or len(value) > 64_000:
                raise ValueError("PDF 提取行数或单行长度超限")
            _append(rows, value, paragraph, pdf_page=page, pdf_line=line)
    return rows


def _text_rows(raw):
    """A TXT paragraph is a physical line. Consecutive equal-width TSV rows form a table."""
    text = raw.decode("utf-8-sig")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", text):
        raise ValueError("文本含非法控制字符")
    if max(text.count("\n"), text.count("\r")) > 40_000:
        raise ValueError("文本行数超过上限")
    lines = text.splitlines()
    rows = []

    i = table = 0
    while i < len(lines):
        tabs = lines[i].count("\t")
        j = i + 1
        while tabs and j < len(lines) and lines[j].count("\t") == tabs and lines[j].strip():
            j += 1
        if j == i + 1 or not lines[i].strip():
            _append(rows, lines[i], i + 1)
            i += 1
            continue
        if tabs >= 256:
            raise ValueError("表格超过 256 列")
        table += 1
        for row, line in enumerate(lines[i:j], 1):
            for col, value in enumerate(line.split("\t"), 1):
                _append(rows, value, i + row, [table, row, col, 1, row])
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


def _read_source(file):
    with file.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if not 0 < len(raw) <= MAX_BYTES:
        raise ValueError("文件为空或超过 32 MiB")
    return raw


def _document(file, structure, entity, *, raw=None):
    from engine.documents import hierarchy

    title = word.clean(unicodedata.normalize("NFC", file.stem))
    if not title or risky(title) or any(ord(c) < 32 for c in file.name):
        raise ValueError("请使用普通文档标题作为文件名")
    if raw is None:
        raw = _read_source(file)
    group, parse = {
        ".docx": ("本地 Word", word.parse),
        ".pdf": ("本地 PDF", _pdf_rows),
        ".txt": ("本地文本", _text_rows),
    }[file.suffix.lower()]
    rows = parse(raw)

    if not rows or len(rows) > 40_000:
        raise ValueError("没有可用正文或分块数量超限")
    if structure:
        structure.annotate(rows)
    hierarchy.build(dict(rows=rows), mode="bio" if structure else "style")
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
        group=group,
        filename=file.name,
        url="",
    )
    return info, rows


def _chunks(title, rows):
    """Emit only literal leaf text. Higher-level context stays in searchable metadata."""
    payload = []
    accepted = {r["line"]: r for r in rows if r["safe"]}
    for r in rows:
        if not r["safe"]:
            continue
        heads = [accepted[n]["text"][:48] for n in r["headers"] if n in accepted]
        path = " / ".join(dict.fromkeys([title, *r["path_labels"], *heads]))
        locator = f"第{r['line']}行"
        if "pdf_page" in r:
            locator += f"（PDF 第{r['pdf_page']}页）"
        meta = dict(
            original_title=path[:512],
            locator=locator,
            kind="table" if r["cell"] else "article" if r["article"] else "text",
        )
        payload.append(json.dumps(dict(content=r["text"], metadata=meta), ensure_ascii=False))
    if not payload:
        raise ValueError("无可用正文，目录、页码和风险片段不进入索引")
    return "\n".join(payload).encode("utf-8")


def _mount(idx, records):
    """Map per-source logical lines to actual SQLite IDs, including sparse IDs."""
    from engine.documents.coordinates import line_of

    keys = {}
    idx.meta = {}
    for d in idx.docs:
        key = (d["source"], line_of(d))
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


def library(
    db, source=None, *, structure_model=None, entity_model=None, dense_path="", cache_dir=None
):
    """Return Store and the very same Index instance the Agent will use in this process."""
    from engine.documents import context as document_context
    from engine.documents.articles import Outline
    from engine.retrieval.postings import accelerate

    files = source_files(source)
    cache = Cache(cache_dir)
    namespace = (
        key_for(FORMAT, "label-first-v2", model_key(structure_model), model_key(entity_model))
        if cache_dir is not None
        else None
    )
    models = None
    documents, seen, keys = [], set(), []
    for file in files:
        try:
            raw = _read_source(file)
            key = key_for("document", namespace, file.name, sha256(raw).hexdigest())
            keys.append(key)
            saved = cache.get(key)
            if saved is not None:
                info, rows = json.loads(saved)
                for row in rows:
                    for field in ("bio", "ner", "merged_left"):
                        if field in row:
                            row[field] = [tuple(span) for span in row[field]]
                cache.stats["documents_reused"] += 1
            else:
                if models is None:
                    from training.legacy import bio_model

                    models = (
                        bio_model(structure_model, "structure", LocalBIO)
                        if structure_model
                        else None,
                        bio_model(entity_model, "condition", LocalBIO) if entity_model else None,
                    )
                info, rows = _document(file, *models, raw=raw)
                # Exclude rejected body text from the persisted structural cache.
                accepted = {r["line"]: r for r in rows if r["safe"]}
                rows = list(accepted.values())
                for r in rows:
                    r["path"] = [n for n in r["path"] if n in accepted]
                    r["path_labels"] = [accepted[n]["label"] for n in r["path"]]
                if cache_dir is not None:
                    cache.put(
                        key,
                        json.dumps(
                            [info, rows], ensure_ascii=False, separators=(",", ":")
                        ).encode(),
                    )
                cache.stats["documents_parsed"] += 1
            title = unicodedata.normalize("NFKC", info["title"]).casefold()
            if title in seen:
                raise ValueError("文件标题重复，请先重命名")
            seen.add(title)
            documents.append((info, rows))
        except (ValueError, BadZipFile, ParseError, KeyError) as exc:
            raise ValueError(f"{file.name} 无法导入，{exc}") from exc

    snapshot = key_for("snapshot", namespace, keys)
    hit = cache.restore(snapshot, Path(db))
    store = Store(db, seed=False)
    counts = {version["name"]: version["count"] for version in store.versions()}
    if not hit and counts:
        raise ValueError("每次构建文库请使用新的数据库，避免历史原件与当前文件混用")
    records, catalog = {}, []
    for info, rows in documents:
        name = info["id"] + ".jsonl"
        # Rebind parent links to this snapshot, even where file-local lines were reused.
        if not hit:
            try:
                count = store.ingest(name, _chunks(info["title"], rows), info["project"])["count"]
            except ValueError as exc:
                raise ValueError(f"{info['filename']} 无法导入，{exc}") from exc
        else:
            count = counts[name]
        catalog.append(dict(info, source=name, count=count))
        records.update({(name, r["line"]): r for r in rows})
    idx = store.index(dense_path, cache=cache)
    idx.cache_stats = cache.stats
    idx.catalog = catalog
    idx.names = {row["project"]: row["title"] for row in catalog}
    idx.lookup = {x["id"]: x for x in idx.docs}
    idx.outline = Outline(idx)
    _mount(idx, records)
    accelerate(idx)
    document_context.prepare(idx)
    if not hit:
        cache.publish(snapshot, store)
    return store, idx
