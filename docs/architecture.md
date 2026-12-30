# 一次查阅怎样变成一条可复核的回答

在文件名相近、同一段里写了多组限额的文库中，查到关键词只能证明可能找到了材料。系统依次决定应读哪份文件、应取哪些段落、哪些原文可以绑定到这次提问。三个阶段分别保留可检查的信息。

## 从原件到索引

[入口](../launch.py)调用 [library](../public_ingest.py)。每次启动重新计算内容摘要，核对并复用[文档、向量和 SQLite 快照](cache.md)。每个进程在私有工作副本上查询。目录中的文件按稳定顺序处理，文库快照绑定文件清单和索引行内容。对话与笔记另存。

```mermaid
flowchart LR
    A[DOCX、TXT 或文字版 PDF] --> B[段落与表格坐标]
    B --> C[样式、目录、编号与可选结构 BIO]
    C --> D[章节树与原文叶节点]
    D --> E[路径、表头、引用、上下文关联]
    D --> F[可选条件实体 BIO]
    E --> G[文库索引]
    F --> G
    G --> H[BM25 与可选 BGE]
```

- [DOCX 解析](../engine/documents/word.py)保留段落、表格和行列位置。换行与空白归一化后，偏移针对归一化文本。
- [层级判断](../engine/documents/hierarchy.py)建立结构关系。叶节点保留可定位的原文字段，`idx.meta[id].links` 指向章节、前导段、交叉引用、表头与子节点。检索后再按需补充这些信息。
- [检索索引](../zhangheng/search.py)保留倒排特征。可选 [BGE](../zhangheng/dense.py)提供向量，候选受文件范围约束。[候选扩展](../engine/retrieval/expansion.py)可在候选多于一项时调用本地重排器。
- [训练入口](../training/train.py)分别处理结构 BIO、条件 BIO 与句对排序。条件实体可用于结构化检查，问答仍需要原文证据。没有权重时不启用这些模型。详见[入库说明](ingestion.md)与[训练数据合同](models.md)。

## 从提问到引用

[LangGraph 装配入口](../engine/graph/workflow.py)只编译当前工作流。[运行时](../engine/graph/runtime.py)创建一个 Agent 和一个文库适配器，按会话串行提交。[状态定义](../engine/graph/state.py)集中管理节点可读写的字段。会话、选档与图执行各有独立入口。

| 变更目标 | 从哪里开始 |
| --- | --- |
| 识别标题与打开文件 | [opening.py](../engine/graph/opening.py)只在本地目录有依据时绑定文件 |
| 切档、改口和歧义 | [DocumentRouter](../engine/routing/router.py)先定位文件，再按明确指代、可信历史和候选证据决定范围。每个策略是独立函数 |
| 保存会话 | [Ledger](../engine/memory/journal.py)在同一处提交本轮事件、标签与摘要。[兼容层](../engine/memory/compatibility.py)在读取旧会话时转换字段 |
| 提取与校验 | [模型抽取](../engine/models/reader.py)和[本地核验](../engine/evidence/inference.py)使用同一个运行时协议 |
| 模型接入 | [服务配置](../engine/models/settings.py)区分无推理、本机模型和智谱云端。[传输层](../engine/models/transport.py)控制认证、请求大小和超时 |

本地阅览沿用旧工作台的会话目录。本机推理与云端各自使用独立子目录。当前 API 的条款对照入口为 `/api/compare`，前端和后端应一起升级。

```mermaid
flowchart TD
    A[intake 输入检查] --> B[remember 恢复范围]
    A -->|拒绝或澄清| J[verify 核对引用]
    B -->|打开文件或澄清| J
    B --> C[partition 拆分问点]
    C -->|无法定位| J
    C --> D[gather 候选召回]
    D -->|无可用结果| J
    D -->|按条直查| I[publish 组装答案]
    D --> E[expand 补全关联上下文]
    E --> F[attribute 提取短语或表格编号]
    F --> G[validate 绑定与检查]
    G -->|仍有未决问点| H[reconcile 复核]
    G --> I
    H --> I
    I --> J
    J --> K[commit 更新会话]
```

### 先固定文件，再看条文

输入明确文件名时，系统由本地目录生成概览和目录。它继承文件身份，不把概览摘录当成下一问的证据。相似标题进入候选状态。用户指定版本、改口或清空后，旧线索能否继续用由[文件路由](../engine/routing/router.py)和[历史可信度检查](../engine/routing/history.py)决定。

### 问点与取证分开

[问题拆分和表格路由](../engine/graph/nodes.py)保留原问题。不同检索视角可以找到同一段，多项数值也可能共享一处证据。单纯返回三个段落并不能证明答完了三个问点。

[正文与表格核验](../engine/evidence/inference.py)区分原文摘取和表格编号。表格同时参考[行列上下文](../engine/tables/rows.py)。[模型接口](../engine/models/reader.py)只接受预期的结构化响应。应用回查源行并构建最终引用，模型不能自行指定外部链接。最终发布前再做[证据核对](../engine/evidence/coverage.py)。这条路径可拦截许多虚构短语，无法单靠字面回查证明语义成立。

## 会话到底保存多久

历史与运行时上下文是两种不同的存储。普通模式把本地会话存入 SQLite，可跨启动查看。临时模式在正常关闭后清理。进程异常退出可能留下临时文件。历史读取按页进行，选用的工作记忆有独立预算。

| [默认参数](../engine/memory/journal.py) | 作用 |
| --- | --- |
| recent = 4 | 取最近 4 张会话卡片 |
| files = 8 | 加载至多 8 份文件的历史位置线索 |
| block = 8 | 每 8 轮生成一组本地历史摘要索引 |
| hint = 224 | 限制可复用的文本提示长度，单位为字符 |
| focus = 62 | 约束短主题片段长度 |
| pending = 3 | 控制未确定文件候选的延续轮次 |

这些值是可调预算，不是最优性结论。历史索引保留文件、轮次和短主题等信息，详情见[会话日志](../engine/memory/records.py)和[记忆选择](../engine/graph/followup.py)。正文证据每一问重新查询。清空上下文会推进继承边界，已有记录仍可阅读。若要移除会话，应使用删除功能。删除对话不会删除单独收藏的笔记。

## 其他入口与验证

| 需要定位的问题 | 对应实现与检查 |
| --- | --- |
| 旧页面写进新文库，或模式悄悄变化 | [HTTP 处理](../zhangheng/web.py)验证 Host、Origin、快照和模式，[集成测试](../tests/test_workbench.py)模拟失效请求 |
| 新旧版本对照产生空白条款 | [条款对齐](../engine/workbench/compare.py)分开呈现配对与未配对候选 |
| 笔记引用过期、并发覆盖 | [证据笔记](../engine/workbench/notebook.py)在更新与导出时校验 |
| 证据齐全但回答不正确 | [模拟模型的真实图测试](../tests/test_inference.py)隔离请求构建、回执解析和整题绑定。[回放工具](evaluation.md)分开记录召回与答案 |

已知反例包括同一条内不同身份的额度串用、回答只覆盖多个问点中的一部分、普通表格取到附近行，以及年度表格后的短追问丢失范围。建议用两个角色、两组刻意接近的数值构造反例，同时断言每项答案的主体、条件、地址和数量。对真实文档作泛化判断时，应另行冻结代码、文档分组与判卷口径并独立审阅。
