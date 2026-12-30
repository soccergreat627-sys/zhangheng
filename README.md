<div align="center">

# Zhangheng (章衡)

Evidence-Grounded Local RAG & Multi-Turn QA Workbench for Long Regulatory Documents

[![CI](https://github.com/soccergreat627-sys/zhangheng/actions/workflows/ci.yml/badge.svg)](https://github.com/soccergreat627-sys/zhangheng/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-086858?style=flat)](LICENSE)
![Python 3.11 | 3.12](https://img.shields.io/badge/Python-3.11%20%7C%203.12-365B78?style=flat)
![LangGraph](https://img.shields.io/badge/LangGraph-245C57?style=flat)
![PyTorch BERT](https://img.shields.io/badge/PyTorch-BERT-454F5B?style=flat)

**English** · [中文文档](README_zh.md) · [Architecture](docs/architecture.md) · [152-Doc Blind Eval](docs/field-evaluation.md) · [Quick Start](#quick-start)

</div>

<p align="center">
  <img src="docs/overview.png" width="560" alt="Chinese document workbench showing a selected policy, a cited excerpt, a chapter outline and the follow-up input">
  <br>
  <em>Open the outline from the left sidebar, trace answers to sources in the center, or compare a second clause on the right.</em>
</p>

<details>
<summary>View the start screen</summary>

![Start screen with a sample policy and tools for reading, comparison, notes and session history](docs/home.png)

</details>

## Key Highlights & Field Evaluation Snapshot

- **Extractive grounding.** The model returns only phrases or table cell IDs. Local checks reject fabricated quotes and bind citations to source offsets or cells.
- **Stateful document routing.** A LangGraph state machine resolves file references against a SQLite session ledger before retrieval. Ambiguous references can trigger clarification.
- **Hybrid retrieval.** BM25 and BGE retrieve within the selected document. An optional self-trained BERT cross-encoder reranks up to 12 passages.
- **Local-first privacy.** Browse offline or use a local OpenAI-compatible endpoint for QA. Local failures never trigger a cloud fallback.

| Measure | Evaluation scope | Result |
| --- | --- | --- |
| Blind evaluation | 3 batches · China’s State Council Gazette | **152 previously unseen regulatory documents · 1,311 simulated turns** |
| Strict turn pass rate | Batch 2 · 357 turns | **43.70% → 75.91%** (156 → 271 passes) |
| Tokens and P95 latency | Batch 2 · all 357 turns | **-39.8%** (146,281 → 88,117 tokens) · **-21.8%** (3.16 → 2.47 s) |
| Cross-encoder ablation (off → on) | Batch 1 · 327 reranked turns with reference passages, fixed history | MRR **0.791 → 0.854** · NDCG@5 **0.824 → 0.877** |
| Ordinal file references | Release evaluation · 17 of 84 turns | **2/17 → 15/17** correct |

We tested a different frozen candidate against the [same baseline in each batch](docs/field-evaluation.md) and dropped model-generated paragraph IDs after passes on three-part questions fell from 73/180 to 65/180 in Batch 1.

## Architecture Overview

```mermaid
flowchart LR
    subgraph Input["Intent"]
        direction TB
        Q["User multi-turn query"] --> I["Kernel-ridge intent router<br/>BGE + character n-grams"]
    end
    subgraph QA["Document QA"]
        direction TB
        G["LangGraph state machine<br/>Document scope lock + SQLite ledger"]
        G --> H["Hybrid retrieval<br/>BM25 + BGE ONNX"]
        H --> B["BERT cross-encoder reranking"]
        B --> M["Constrained LLM<br/>Local OpenAI-compatible API or cloud<br/>JSON spans or cell IDs only"]
    end
    subgraph Output["Verification"]
        direction TB
        V["Local evidence grounding<br/>and offset verification"] --> A["Cited answer and notes"]
    end
    Input --> L["Deterministic local ops<br/>Outline or article lookup"]
    Input --> QA
    L --> Output
    QA --> Output
    classDef default fill:#edf6f3,stroke:#50877b,color:#123c34
    style Input fill:transparent,stroke:#889a9b
    style QA fill:transparent,stroke:#889a9b
    style Output fill:transparent,stroke:#889a9b
```

The diagram shows the model-enabled path. The default installation supports local lookup without BGE, BERT or an LLM. LangGraph also manages local operations and records the result after verification.

## Quick Start

Use Python 3.11 or 3.12 in a virtual environment. Run one mode at a time.

```sh
git clone https://github.com/soccergreat627-sys/zhangheng.git
cd zhangheng
python -m pip install -r requirements.txt
```

**Offline default** — Open the bundled examples at [127.0.0.1:16819](http://127.0.0.1:16819/). No API key or model download is required.

```sh
python launch.py --temporary
```

Enter `云岫研修院学术交流资助细则` to open a sample policy, then `第四条原文` to read Article 4. Use `--source ./documents` for your own DOCX or UTF-8 TXT files. Text-based PDFs require [optional dependencies](docs/pdf.md).

**Local OpenAI-compatible model** — Start a local Chat Completions server and substitute its port and exact model ID.

```sh
python launch.py --temporary --local-url http://127.0.0.1:11434/v1 --local-model example/text-model:small
```

**Cloud mode** — Set `ZHIPU_API_KEY` in the process environment. This mode sends the question, relevant context and candidate excerpts to Zhipu’s `glm-4-flashx-250414`. Use only material cleared for external processing. Charges may apply.

```sh
python launch.py --temporary --online
```

**Regression tests**

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

## Documentation

<details>
<summary>Engineering guides and evaluation reports (Chinese)</summary>

| Area | Guides |
| --- | --- |
| Runtime | [Graph, routing and memory](docs/architecture.md) · [Local model server](docs/local-model.md) |
| Indexing | [Ingestion and source coordinates](docs/ingestion.md) · [Incremental caching](docs/cache.md) · [Text-based PDFs](docs/pdf.md) |
| Models | [BERT training](docs/models.md) · [Checkpoint migration and parity checks](docs/legacy.md) |
| Evaluation | [Regression and scoring](docs/evaluation.md) · [Field results, ablations and per-turn data](docs/field-evaluation.md) |
| Project | [Security and data handling](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE) |

</details>

## Known Limitations

- The interface and evaluation corpus are in Chinese. PDF ingestion requires a text layer. Scanned-page OCR and PDF table layout reconstruction are unsupported.
- The self-trained BERT checkpoints are not distributed. Reproducing the model-enabled runs requires compatible weights and access to the evaluation model.
- Correct offsets do not guarantee correct interpretation. In Batch 2, only 58 of 85 three-part questions passed when all target phrases appeared in the prompt. Three-part P95 rose from 2.70 to 3.76 seconds.
- The final release was independently tested only on the 84-turn document-reference set. It still produced eight turns with incorrect citations.
