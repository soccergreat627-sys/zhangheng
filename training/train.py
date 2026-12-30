"""Train one local model per task, select on dev, evaluate the saved checkpoint once."""

import argparse
import json
import math
import random
from pathlib import Path
from statistics import mean

from .bio import decode, encode, labels_for, span_metrics, viterbi
from .data import read_data
from .reranker import (
    FORMAT,
    LocalReranker,
    logits,
    make_head,
    open_backbone,
    paired_batch,
    rank_metrics,
)

SEED = {"structure": 481, "condition": 6051, "rank": 5171}


def tag_batch(tokenizer, rows, limit, device, task):
    import torch

    enc = tokenizer(
        [x["text"] for x in rows],
        padding=True,
        return_offsets_mapping=True,
        return_tensors="pt",
        truncation=False,
    )
    offsets = enc.pop("offset_mapping").tolist()
    if enc["input_ids"].shape[1] > limit:
        raise ValueError("long BIO example: split at a boundary outside all annotated spans")
    targets = [
        encode(x["text"], pos, x["spans"], task) for x, pos in zip(rows, offsets, strict=True)
    ]
    if any(all(y == -100 for y in row) for row in targets):
        raise ValueError("no content tokens")
    return enc.to(device), torch.tensor(targets, device=device), offsets


def token_loss(scores, target, task):
    import torch

    raw = torch.nn.functional.cross_entropy(
        scores.transpose(1, 2), target, reduction="none", ignore_index=-100
    )
    weight = target.ne(-100).float()
    if task == "condition":
        # In this schema B tags are odd IDs. Do not let background tokens
        # drown out the relatively sparse boundaries of entities.
        weight *= torch.where(target == 0, 0.6, torch.where(target % 2 == 1, 1.6, 1.0))
    return (raw * weight).sum() / weight.sum()


def pair_loss(scores, row):
    import torch

    positive = torch.tensor([bool(c["label"]) for c in row["candidates"]], device=scores.device)
    delta = scores[~positive][None, :] - scores[positive][:, None]
    return torch.nn.functional.softplus(delta).mean()


def rank_batch(tokenizer, row, limit, device):
    texts = [x["text"] for x in row["candidates"]]
    return paired_batch(tokenizer, row["query"], texts, limit, device)


def evaluate_tags(model, tokenizer, rows, task, limit, batch_size, device):
    import torch

    labels = labels_for(task)
    if [model.config.id2label[i] for i in range(len(labels))] != labels:
        raise ValueError("label order mismatch")
    expected, predicted = [], []
    model.eval()
    with torch.inference_mode():
        for i in range(0, len(rows), batch_size):
            batch = rows[i : i + batch_size]
            x, _, offsets = tag_batch(tokenizer, batch, limit, device, task)
            emissions = model(**x).logits.cpu().tolist()
            for row, pos, raw in zip(batch, offsets, emissions, strict=True):
                content = [(a, b) for a, b in pos if a < b]
                tags = viterbi([r for (a, b), r in zip(pos, raw) if a < b], labels)
                predicted.append(decode(content, tags, labels))
                expected.append([tuple(s) for s in row["spans"]])
    metrics = span_metrics(expected, predicted)
    return metrics


def checkpoint_metrics(task, folder, rows, limit, batch_size, device):
    if task == "rank":
        with LocalReranker(folder, device) as ranker:
            scores = [
                ranker.score(row["query"], [x["text"] for x in row["candidates"]]) for row in rows
            ]
        return rank_metrics(rows, scores)
    from transformers import BertForTokenClassification, BertTokenizerFast

    model = BertForTokenClassification.from_pretrained(
        folder,
        local_files_only=True,
        use_safetensors=True,
    ).to(device)
    tokenizer = BertTokenizerFast.from_pretrained(folder, local_files_only=True)
    return evaluate_tags(model, tokenizer, rows, task, limit, batch_size, device)


def train(args):
    import torch
    from safetensors.torch import save_file
    from transformers import BertForTokenClassification

    task, out = args.task, args.output
    if out.exists():
        raise FileExistsError("choose a new checkpoint directory")
    if args.batch_size < 1 or args.epochs < 1:
        raise ValueError("epochs and batch size must be positive")
    data = read_data(args.data, task)
    seed = SEED[task]
    rng = random.Random(seed)
    torch.manual_seed(seed)
    tokenizer, encoder = open_backbone(args.base)
    device = torch.device(args.device)
    limit = min(encoder.config.max_position_embeddings, args.max_length)
    if limit < 8:
        raise ValueError("sequence length must be at least 8")
    if task == "rank":
        model = None
        head = make_head(encoder)
        head_lr, top_lr = 2e-4, 3e-5
    else:
        labels = labels_for(task)
        config = encoder.config
        config.id2label = dict(enumerate(labels))
        config.label2id = {s: i for i, s in enumerate(labels)}
        config.classifier_dropout = 0.15 if task == "condition" else 0.1
        model = BertForTokenClassification(config)
        model.bert = encoder
        head = model.classifier
        head_lr, top_lr = (4e-4 if task == "condition" else 3e-4), 4e-5

    encoder.requires_grad_(False).to(device)
    head.to(device)
    depth = 2 if task == "condition" else 1
    layers = encoder.encoder.layer[-depth:]
    layers.requires_grad_(True)
    groups = [
        {"params": layer.parameters(), "lr": top_lr if layer is layers[-1] else 2.5e-5}
        for layer in layers
    ]
    groups.append({"params": head.parameters(), "lr": head_lr})
    optimizer = torch.optim.AdamW(groups, weight_decay=0.01)
    trainable = [p for group in optimizer.param_groups for p in group["params"]]
    out.mkdir(parents=True)
    metadata = {
        "task": task,
        "seed": seed,
        "max_length": limit,
        "samples": {k: len(v) for k, v in data.items()},
        "fixture_only": args.data is None,
        "trainable": sum(p.numel() for p in trainable),
        "learning_rates": [g["lr"] for g in optimizer.param_groups],
        "epochs": [],
    }
    best = -math.inf
    for epoch in range(args.epochs):
        examples = list(data["train"])
        rng.shuffle(examples)
        if model is not None:
            model.train()
            examples.sort(key=lambda row: len(row["text"]))
        # Disable dropout in the frozen embedding and lower encoder blocks.
        encoder.eval()
        layers.train()
        head.train()
        step = 1 if task == "rank" else args.batch_size
        batches = [examples[i : i + step] for i in range(0, len(examples), step)]
        rng.shuffle(batches)
        losses = []
        for batch in batches:
            optimizer.zero_grad(set_to_none=True)
            if task == "rank":
                row = batch[0]
                x = rank_batch(tokenizer, row, limit, device)
                loss = pair_loss(logits(encoder, head, x), row)
            else:
                x, y, _ = tag_batch(tokenizer, batch, limit, device, task)
                loss = token_loss(model(**x).logits, y, task)
            if not torch.isfinite(loss):
                raise ValueError("non-finite loss")
            loss.backward()
            torch.nn.utils.clip_grad_norm_(trainable, 1.0, error_if_nonfinite=True)
            optimizer.step()
            losses.append(loss.detach().item())

        encoder.eval()
        head.eval()
        if task == "rank":
            with torch.inference_mode():
                predictions = [
                    logits(encoder, head, rank_batch(tokenizer, row, limit, device)).tolist()
                    for row in data["dev"]
                ]
            dev = rank_metrics(data["dev"], predictions)
            metric = dev["mrr"]
        else:
            dev = evaluate_tags(model, tokenizer, data["dev"], task, limit, args.batch_size, device)
            metric = dev["f1"]
        record = {"epoch": epoch + 1, "loss": mean(losses), "dev": dev}
        metadata["epochs"].append(record)
        print(json.dumps(record), flush=True)
        if metric > best:
            best = metric
            metadata["selected_epoch"] = epoch + 1
            tokenizer.save_pretrained(out)
            if task == "rank":
                encoder.save_pretrained(out, safe_serialization=True)
                save_file(
                    {k: v.detach().cpu().contiguous() for k, v in head.state_dict().items()},
                    str(out / "rank_head.safetensors"),
                )
                spec = {"format": FORMAT, "max_length": limit}
                (out / "ranker.json").write_text(json.dumps(spec), encoding="utf-8")
            else:
                model.save_pretrained(out, safe_serialization=True)

    # Evaluate only the selected checkpoint, loaded through the production model format.
    encoder.cpu()
    head.cpu()
    if task == "rank":
        for split in ("dev", "test"):
            metadata[f"{split}_input_order"] = rank_metrics(
                data[split], [[0.0] * len(r["candidates"]) for r in data[split]]
            )
    metadata["test"] = checkpoint_metrics(task, out, data["test"], limit, args.batch_size, device)
    (out / "training.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", choices=list(SEED), required=True)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--data", type=Path, help="folder with train/dev/test JSONL")
    source.add_argument("--example", action="store_true", help="tiny fictional pipeline check")
    parser.add_argument("--device", default="cpu", choices=["cpu", "cuda"])
    parser.add_argument("--epochs", type=int)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--max-length", type=int, default=192)
    args = parser.parse_args()
    if args.epochs is None:
        args.epochs = 2 if args.task == "rank" else 3
    result = train(args)
    print(json.dumps({k: result[k] for k in ("fixture_only", "selected_epoch", "test")}))


if __name__ == "__main__":
    main()
