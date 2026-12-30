# 导入文档与核对引用

工作台的示例和自备文档走同一个入口 [public_ingest.library](../public_ingest.py)。默认读取 [examples/documents](../examples/documents) 的虚构制度。入库、浏览和关键词检索可以离线运行。开启在线问答后，问题和必要的候选原文会发往模型服务。请先确认材料可以披露。

## 准备文库

安装依赖后，在仓库根目录运行以下命令。把 `examples/documents` 换成自己的本地路径。`--temporary` 让本次会话和笔记在退出时丢弃。

```bash
python launch.py --source "examples/documents" --temporary
```

- 每份制度一个文件，使用完整标题作为文件名，例如 `研修生借用办法（修订版）.docx`。目录中标题相同的文件 会被视为冲突。文件扩展名不参与文档标题匹配。
- 支持单个文件或单层目录。支持 `.docx`、UTF-8 `.txt`（允许 BOM）和[带文字层的 PDF](pdf.md)。忽略子目录、符号链接、点开头的文件和 Word 临时文件。旧版 Word 文件需先另存为 DOCX。
- 每个原件最多 32 MiB，最多 40,000 个片段。导入还会检查 Word 内部文件大小、压缩率、XML 和生成的索引内容。长材料宜按真实的独立文件划分，保留用于区分同名制度的机构和版本。
- TXT 每行一个段落。连续两行及以上、制表符数量一致的非空行按表格解析，第一行作为列名。用真实 Tab 分隔，用空行隔开相邻表格。空单元格保留所在列的位置。多个空格不会划分列。

下面示例中的三列用 Tab 分隔。

```text
第一章 办理流程
第一条 申请人应在活动前提交登记表。
第二条 材料不齐的，按第一条重新提交。

附表 受理安排
事项	窗口	办理时长
登记	一号	2个工作日
补交	二号	1个工作日
```

## 用 Python 查看索引

在仓库根目录运行，要求已安装项目基础依赖。将下面的 `source=None` 换成自己的文件夹或文件路径即可指定文库。

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from public_ingest import library

with TemporaryDirectory() as temp:
    store, index = library(Path(temp) / "snapshot.db", source=None)
    assert store.index("") is index
    for doc in index.catalog:
        print(doc["filename"], doc["count"], doc["raw_sha256"])
    for fragment in index.docs:
        row = index.meta[fragment["id"]]
        if row["cell"]:
            print(fragment["project"], row["cell"], row["path_labels"], row["text"])
            print("关联表头", [index.lookup[i]["text"] for i in row["links"]["table"]])
            break
```

数据库存储原文片段，结构和坐标附加在进程内的同一个索引上。每次调用请传一个空白数据库路径。若导入中断，修复原文件并从新的临时目录重建。请勿把含原文的数据库、会话或本地模型提交到仓库。传入本地向量模型时，后续取索引也要使用相同的 `dense_path`。

## 从检索结果回到原件

首先用 `index.meta[片段 ID]` 取得来源信息。随后按下表解释字段。

| 字段 | 含义 |
| --- | --- |
| `index.catalog` 中的 `filename`、`raw_sha256` | 文件名与原始字节的 SHA-256，供核对副本和版本 |
| `p` | DOCX 正文中的段落序号或 TXT 物理行号，从 1 开始。空段、修订和表格可能使编号不连续 |
| `line` | 文件内分块后的逻辑行号，从 1 开始，检索结果中的“第 N 行”对应此值 |
| `pdf_page`、`pdf_line` | 文字版 PDF 的物理页号与页内文本行序号，从 1 开始 |
| `start`、`end` | 归一化段落内的字符区间，左闭右开，从 0 开始。TXT 表格按单元格单独计数 |
| `cell` | 表序、行号、起始列、横向跨度、纵向合并起始行，均从 1 开始。非表格为 `None` |
| `path_labels`、`article`、`reason` | 章节路径、归一化条号和当前节点的结构判定依据 |
| `links` | 同一原件内的祖先、直接子节点、表头与行名、条号引用和上文引导句，值为当前索引的片段 ID |
| `ner` | 启用条件模型后提供的标签与片段内字符区间，可用 `row["text"][a:b]` 核对 |

原件段落会合并连续空白、去除首尾空白，然后按标点和长度拆分为最多 530 字的片段。字符区间不能直接用作压缩包或文本文件的字节偏移。Word 目录和独立页码行不会作为正文证据。系统不渲染 Word，无法保证屏幕分页和打印页码一致。扫描件中的图像文字需要另行 OCR。文档中的指令性片段会经过启发式筛查，使用前仍应检查来源。

## 可选的两个 BIO 分类器

本地模型使用 [training](../training) 的导出格式，分别传入目录。两项都可独立省略。

```python
with TemporaryDirectory() as temp:
    store, index = library(
        Path(temp) / "snapshot.db",
        source="examples/documents",
        structure_model="models/structure",
        entity_model="models/condition",
    )
```

- 结构分类器预测 `NUMBER`、`TITLE`、`PAGE`。分层决策结合编号、目录、样式、排版与标题预测。单独的页码预测不会删除正文。
- 条件分类器预测 `SUBJECT`、`MONEY`、`TIME`、`CONDITION`、`EXCEPTION`。实体与原文片段一起保留，可用于核对条件和取值。分类器结果不能替代原件引用。
- 两者都要求匹配的 BIO 标签、快速分词器、模型配置和 safetensors 权重。只读本地目录，不开启远程代码。分词超过模型窗口时，按原始字符偏移拼接各窗输出，再用 Viterbi 约束 BIO 标签转移。
- 不传模型时使用编号、样式、目录等判定结构。检索时的 Cross-Encoder 是另一任务，其权重与两个 BIO 分类器不通用。

工作台可直接传入同样的本地模型目录。请先安装 `requirements-ml.txt` 中的依赖并准备好权重。

```bash
python launch.py --source "examples/documents" --structure-model "models/structure" --entity-model "models/condition"
```

自带测试会生成微型 Word 文件验证样式、修订内容过滤、合并列和源坐标。在安装训练依赖的环境中，还会临时创建小型模型，核对本地权重加载、标签校验和跨窗口偏移。这些检查只验证流程正确性，不衡量真实公文泛化效果。
