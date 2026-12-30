# 迁移原项目自训 BERT

已有原项目训练产物时，从这里开始。迁移过程保留原分词、任务头、解码和排序逻辑。仓库只包含转换器、运行适配器和测试。权重、原始语料、训练数据均在本地保管。没有原文件的用户可以选用[独立训练流程](models.md)，也可以直接运行基础检索。

## 为什么需要迁移

原模型由一份 TensorFlow/Keras H5 和三个 PyTorch 增量组成。只加载增量会缺失词嵌入和大部分编码层。原目录结构头的标签顺序是 `PAD, B-NUMBER, I-NUMBER, B-TITLE, I-TITLE, B-PAGE, I-PAGE, O`，其中 `O` 在末尾。公开训练流程使用七个标签，且 `O` 在首位。两者不可直接替换。

| 导出目录 | 增量覆盖范围 | 覆盖张量 / 全部张量 | 参数量 |
| --- | --- | ---: | ---: |
| structure | 第 12 个编码层、8 类结构头 | 18 / 201 | 102,273,800 |
| condition | 第 11 和 12 个编码层、11 类条件头 | 34 / 201 | 102,276,107 |
| rank | 第 12 个编码层、交叉编码打分头 | 20 / 203 | 102,279,169 |

各任务各自覆盖对应的编码层和任务头。转换器检查原始输入的固定 SHA-256、张量集合、形状、类型和有限值。加载时严格匹配任务、标签、来源摘要、词表、配置和完整权重。文件缺失或损坏时抛出错误。摘要只能核对一致性，请自行保管输出目录，仅加载可信的本地文件。

## 一次性转换

使用原始文件，保持以下相对路径。H5 和词表所在目录可用 `--base` 指定，旧工程目录用 `--project` 指定。

~~~text
bert_final/
  bert_ner_incremental_12_24weights.h5
  chinese_L-12_H-768_A-12/
    vocab.txt
    bert_config.json
llm2bgmdl/
  wordbert/catalog.safetensors
  .local/word6/entities/entities.safetensors
  .local/word514/bert/cross_last.safetensors
~~~

在新仓库根目录运行以下命令。输出目录必须尚不存在，建议至少留出 1.3 GB 磁盘空间。转换后仅推理时无需 h5py 或旧工程代码。

~~~bash
python -m pip install -r requirements-ml.txt h5py
python -m training.convert --base ../bert_final --project ../llm2bgmdl --output models/previous
~~~

每个任务目录均包含 `model.safetensors`、`legacy.json`、`bert_config.json` 和 `vocab.txt`。保留清单，工作台据此选择适配器。其他训练批次、其他词表和其他增量没有经过本转换器验证，会被拒绝。

## 启动与核对

~~~bash
python launch.py --temporary --model-dir models/previous
~~~

默认使用仓库的虚构文档。可以加 `--source ./documents`。可以用 `--no-profile --structure-model models/previous/structure` 单独启用结构模型。条件和排序模型对应 `--entity-model` 与 `--reranker`。CLI 也能从 `~/.zhangheng/models.json` 的 `model_dir` 和 `dense_path` 读取本机绝对目录，或发现 `~/.zhangheng/models/{structure,condition,rank}`。显式指定 `--model-dir` 会跳过整个自动配置。Python 的 `application()` 仅使用显式参数。`--temporary` 控制数据保存，不会停用自动配置。CUDA 可用时自动使用 GPU，否则使用 CPU。结构和条件模型参与文档解析，命中文档缓存时可直接复用标注。重排模型用于问答时对多条候选排序。打开文件、直接定位条文等路径不一定触发重排。

以上命令仅开启本地阅览。需要自由问答时可配置[本机模型](local-model.md)，或按[启动说明](../README.md)配置智谱并追加 `--online`。启用智谱后，提问、必要上下文和候选原文会发送给云端，使用前请确认文档已获授权。

运行离线检查。若设置 `ZHANGHENG_MIGRATED_MODELS` 指向包含三个子目录的路径，测试还会分别加载完整模型并检查合成样本的预测，否则跳过实权重测试。

~~~bash
# bash
export ZHANGHENG_MIGRATED_MODELS=models/previous
python -m unittest discover -s tests -p test_legacy.py -v
~~~

~~~bat
rem Windows cmd
set ZHANGHENG_MIGRATED_MODELS=models\previous
python -m unittest discover -s tests -p test_legacy.py -v
~~~

## 输入和输出契约

- 逐个非空白 Unicode 字符做 WordPiece 分词，保留原文坐标。单字对应零片或多片时按未知字符处理。坐标从零起，左闭右开。
- 结构模型跳过表格单元格，优先处理短段和存在目录、编号、标题等信号的段落，最多读取前 115 个字符。每个标签先取最大概率再合并跨度。输出为 `(标签, 起点, 终点, 平均置信度)`，交给层级解析器与文档样式一起使用。
- 条件模型处理可索引正文，用 126 个非空白字符的窗口，窗口重叠 36 个字符。按距离窗口边缘的位置加权融合，再执行 BIO 约束解码。索引接收 `(标签, 起点, 终点)`，标签为主体、金额、时间、条件或例外。短词可能被错识别为主体，标注仅辅助证据选择。
- 重排保留最多 76 个问题字符，长候选按与问题的二元字符重叠选取 112 字窗口。对模型分数标准化后乘以 0.5，加上原始名次的负对数，再稳定排序。系数来自原版，新的语料仍须单独对比。

## 已验证的范围

在持有源文件的机器上，将旧实现与转换后的推理逐项对照。三个模型共 605 个参数张量逐值相等。合成探针覆盖 12 行结构输入的 18 个实体、15 行条件输入的 27 个实体（含跨窗口文本）、3 个查询各 15 个候选。结构标签、位置和保留五位小数的置信度一致，条件标签及位置一致，45 个排序原始分与最终顺序一致。

这些数字检查的是迁移等价性。探针没有评测未见文档上的识别准确率、问答正确率及延迟收益。仓库中可运行的实权重测试使用更小的合成样本，无需旧工程，不能据此重现训练过程或推断线上效果。
