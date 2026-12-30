# 章衡 · Zhangheng

[![CI](https://github.com/soccergreat627-sys/zhangheng/actions/workflows/ci.yml/badge.svg)](https://github.com/soccergreat627-sys/zhangheng/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-MIT-086858)](LICENSE)

**面向中文长公文的本地研读与证据问答工作台。** 输入文件名，打开概览与目录。按条号追问，切换新旧版本，核对原文，把需要的证据和自己的注释一起导出。

[快速启动](#快速启动) · [文库构建](docs/ingestion.md) · [架构与记忆](docs/architecture.md) · [BERT 训练](docs/models.md) · [评测说明](docs/evaluation.md) · [已知局限](#已知局限)

![在虚构研修院制度中打开文件、查看目录并继续追问](docs/overview.png)

## 快速启动

准备 Python 3.11 或 3.12。在本地终端使用以下命令。

```sh
git clone https://github.com/soccergreat627-sys/zhangheng.git
cd zhangheng
python -m venv .venv
```

Windows PowerShell 可直接运行虚拟环境中的 Python。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe launch.py --temporary
```

macOS / Linux 使用以下命令。

```sh
source .venv/bin/activate
python -m pip install -r requirements.txt
python launch.py --temporary
```

浏览器会打开 [本地工作台](http://127.0.0.1:16819/)。端口被占用时加 `--port 0`，以终端显示的地址为准。按 Ctrl+C 退出。默认不需要密钥、GPU 或模型下载。下文的 `python` 均指这个虚拟环境中的解释器。

### 用四份虚构文件试一遍

1. 发送 **云岫研修院学术交流资助细则**。工作台会显示文件概览和章节目录。
2. 发送 **第四条原文**，再问 **下一条原文**。点“存到笔记”给原文添加主题和注释。
3. 打开“条款对照”，分别选择共享实验室预约办法和修订版。检查对齐条款与未配对内容。
4. 在“会话记忆”里核对当前文件与历史线索，在“证据笔记”中筛选并导出 Word 或 HTML。

<details>
<summary>查看首次启动界面</summary>

![未加载用户数据的首页](docs/home.png)

</details>

## 导入自己的文档

```sh
python launch.py --source ./documents --temporary
```

`--source` 接受单个 DOCX、UTF-8 TXT 或含这些文件的目录，只读取第一层。默认每次启动重建索引。省略 `--temporary` 时，会话与证据笔记按文库快照分别保存在用户目录 `~/.zhangheng/`。内容或行号变化后重新分库，切换回原快照可以继续查看历史。详情见[原文坐标、合并单元格和入库限制](docs/ingestion.md)。

## 选择运行方式

| 能力 | 如何开启 | 数据流向 |
| --- | --- | --- |
| 文件定位、目录、按条查阅、对照、笔记与记忆 | 默认 | 本机 |
| 自由提问、多问点抽取、表格问答 | 设置环境变量 `ZHIPU_API_KEY` 后加 `--online` | 问题、必要上下文和候选原文发给智谱 |
| BM25 与 BGE 混合检索 | `--dense-path` | 本机 ONNX 推理 |
| 结构 BIO、条件实体 BIO、相关性重排 | 分别传入 `--structure-model`、`--entity-model`、`--reranker` | 三个独立的本地模型 |

**在线模式仅用于有权外发的材料，可能产生费用。** 应用固定使用智谱 `glm-4-flashx-250414`，通过 `https://open.bigmodel.cn/api/paas/v4/chat/completions` 请求结构化结果。用系统的密钥管理方式注入变量，避免把密钥写到仓库、命令历史或截图中。只设置密钥不会自动开启在线模式。

```sh
python launch.py --online --temporary
```

可以先打开仪器借用管理办法，再问“研修生个人借用仪器，最长借几天，同时最多借几台，领用前多久登记？”并逐项点开证据。遇到回答不完整、条件不符或文件版本不确定时，以原件为准。

<details>
<summary>启用可选检索模型与自训 BERT</summary>

```sh
python -m pip install -r requirements-dense.txt
python scripts/setup_dense.py
python scripts/setup_dense.py --verify-only
python launch.py --dense-path models/bge-small-zh-v1.5
```

首次执行下载脚本会从 Hugging Face 获取固定修订的 [BGE 中文小模型 ONNX 文件与分词器](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/75c43b069aac4d136ba6bc1122f995fedcfd2781)。脚本会核对文件长度和 SHA-256。运行时只读取本机文件。

```sh
python -m pip install -r requirements-ml.txt
```

按照[训练文档](docs/models.md)准备本地中文 BERT、按文档分组的标注数据和独立任务权重。随附合成数据可检查训练、保存和加载流程。仓库未分发自训权重或原始训练语料。

</details>

## 验证与评测

```sh
python -m pip install -r requirements-dev.txt
python -m ruff check .
python -m pytest -q
```

测试自动创建临时文库，在随机本机端口回放对话，模拟模型返回，验证过期页面写入、错引拦截、笔记并发编辑和导出。未安装训练依赖时跳过两项小模型测试。[GitHub Actions](.github/workflows/ci.yml) 在 Windows、Linux 上运行基础检查。

| 随仓库公开的离线回归 | 本地运行结果 |
| --- | --- |
| 4 份虚构文档，117 个可检索片段 | 12/12 章、46/46 条、3/3 附表、48/48 表格坐标 |
| 4 段连续对话 | 26/26 轮通过，10/10 个按条查阅问点命中 |
| 文件范围与外部调用 | 0 轮跨文件误引，0 次外部模型调用 |

以上是可重复运行的功能回归。**它不衡量真实长文泛化、FlashX 语义准确率或生产性能。** [评测指南](docs/evaluation.md)提供独立的 18 轮可选在线题组，说明如何复核证据覆盖、误拒、逐问点命中、整题通过、延迟、调用量和 Token。历史盲测原件、会话和模型回执不随仓库发布。

## 已知局限

- 引用检查能确认原文位置，仍可能误选同一文件中相似主体的条款、漏掉一个问点，或引用相邻表格行。多轮改口和短追问有时会触发澄清。
- 支持层级与坐标恢复，未实现 PDF、扫描件 OCR 或 Word 打印分页还原。自动配对也不能判断修订效力。
- 按单机单用户设计，仅监听回环地址。会话库和导出文件未加密。请先读[安全说明](SECURITY.md)，不要直接暴露到公网。回答仅供查阅，重要决定应核对正式原件。

## 参与开发

先读[架构与代码导航](docs/architecture.md)和[贡献指南](CONTRIBUTING.md)。欢迎用自行编写的最小样例提交可复现的问题。

[MIT License](LICENSE) 允许商用、修改与再分发，请保留版权和许可声明。依赖、外部模型、服务及用户导入资料各自遵循其许可与使用条款。
