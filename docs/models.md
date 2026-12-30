# 训练与验证三个 BERT 模型

如果已经有原项目的 H5 底座、词表和三个训练增量，请先看[实训权重迁移与验证](legacy.md)。

开启模型前，先用同一批文档测量基础检索结果。三个任务单独训练、单独保存，任一项都可独立接入。仓库只附虚构的最小样例和训练代码，不分发预训练模型、历史模型权重或原始训练集。

| 任务参数 | 输入与用途 | 训练范围 | 按开发集选择 |
| --- | --- | --- | --- |
| structure | 标题行，抽取章节编号、标题、页码 | 最后一个编码层和序列标注头 | 严格实体 F1 |
| condition | 正文，抽取主体、金额、时间、条件、例外 | 最后两个编码层和独立的序列标注头 | 严格实体 F1 |
| rank | 同一问题下的多段候选原文，比较相关性 | 最后一个编码层和独立的交叉编码打分头 | MRR |

## 环境与基础模型

从仓库根目录运行，工作台建议使用 Python 3.11 或 3.12。训练依赖见 [requirements-ml.txt](../requirements-ml.txt)，其中包含 PyTorch、Transformers 4.x 和 safetensors。独立训练代码另在 Python 3.10、PyTorch 2.5.1 和 Transformers 4.57.1 下完成过离线测试。训练和本地 BERT 推理仅从本地目录加载模型，无需智谱密钥。

~~~bash
python -m pip install -r requirements-ml.txt
~~~

准备有权使用的中文 BERT 编码器，在下方示例中目录名为 local-bert。该目录应包含 config.json、model.safetensors、vocab.txt 和对应分词器配置。要求完整的 BERT 编码器、WordPiece 词表及双句分段嵌入。目录必须由可信来源提供。旧版 H5 或仅含增量参数的文件不能直接作为这里的基础模型。

先运行离线测试。安装可选依赖后，测试会在临时目录中创建随机初始化的小型 BERT，分别完成三个任务的一轮训练、保存、重载与测试集计分。没有训练依赖时只检查数据、标注和指标。

~~~bash
python -m unittest discover -s tests -p test_training.py -v
~~~

## 运行示例

下列命令使用 [data.py](../training/data.py) 中手写的虚构短句。每个任务使用独立的新目录，防止覆盖既有权重。默认用 CPU，可加 `--device cuda` 使用 GPU。

~~~bash
python -m training.train --task structure --base local-bert --example --epochs 1 --output runs/smoke-structure
python -m training.train --task condition --base local-bert --example --epochs 1 --output runs/smoke-condition
python -m training.train --task rank --base local-bert --example --epochs 1 --output runs/smoke-rank
~~~

示例仅验证流程。每个任务只有 3 条训练样本、1 条开发样本和 1 条测试样本。不要把这些分数当成可用模型的准确率。

## 换成自建数据

每个任务建立一个目录，分别放入 UTF-8 编码的 train.jsonl、dev.jsonl、test.jsonl。每行一个 JSON 对象。先按来源文档及关联版本分组，再分配到三个集合，确保所有候选和标注都有合法的使用权限。加载器检查跨集合重复的文档 ID 和归一化后的整段文本或问题。近似改写、同源文件和候选文本泄漏仍需额外核查。

### 结构与条件

`spans` 中每个三元组依次为起点、终点、类别。位置以原字符串的 Python Unicode 码点为准，从零开始，右端不含。空白也占位置，不能先删除空白再计数。结构标签为 NUMBER、TITLE、PAGE。条件标签为 SUBJECT、MONEY、TIME、CONDITION、EXCEPTION。以下两行分别属于不同任务。

~~~jsonl
{"doc":"demo-a","text":"第一章 资料借阅 .... 3","spans":[[0,3,"NUMBER"],[4,8,"TITLE"],[14,15,"PAGE"]]}
{"doc":"demo-b","text":"申请人应在十日内缴纳五十元。","spans":[[0,3,"SUBJECT"],[5,8,"TIME"],[10,13,"MONEY"]]}
~~~

正文中的普通负例使用空数组。每个任务内部不允许重叠标签，跨任务可以标注同一段。脚本根据快速分词器的字符偏移构造 BIO 标签，屏蔽填充和特殊标记。标注跨越词片内部边界或输入超过长度上限时会报错，先在实体以外切句，避免训练时静默截断。默认上限为 192 个词片，含特殊标记，可通过 `--max-length` 修改，不能超过编码器位置上限。

### 重排

每个问题准备 2 至 64 段候选，至少一条正例和一条负例。候选按上游检索原始排名排列，以便与重排结果进行同池对比。负例可选同文档、相邻条款中主体或条件不一致的内容。正例由可支持问题的原文决定，不能只依赖关键词重叠。

~~~jsonl
{"doc":"demo-c","query":"申请期限多久","candidates":[{"text":"审核结果公示三日。","label":0},{"text":"自收到通知起七日内提出申请。","label":1}]}
~~~

问题和候选组成带分段嵌入的双句输入。问题最多保留 76 个词片，并为候选至少留出一半内容空间。候选超长时保留开头，宜先切分成可覆盖适用条件的段落。打分头使用首标记、问题均值、候选均值、二者绝对差和逐元素积。损失为同组所有正负对的 `softplus(负例分数 − 正例分数)` 均值。重排每次以一组问题为优化单位，`--batch-size` 只用于两个标注任务。

## 训练与接入

~~~bash
python -m training.train --task structure --base local-bert --data datasets/structure --output runs/structure
python -m training.train --task condition --base local-bert --data datasets/condition --output runs/condition
python -m training.train --task rank --base local-bert --data datasets/rank --output runs/rank
~~~

结构和条件默认各训练 3 轮，重排默认 2 轮。固定种子，冻结层关闭 dropout，使用 AdamW 分组学习率和梯度裁剪。条件模型提高实体开头的权重，两个标注任务都用约束 BIO 的 Viterbi 解码。训练会选开发集指标最高的第一份检查点，再重载它做测试。training.json 中可查看随机种子、学习率、逐轮开发集结果及最后测试结果，跨硬件和软件版本可能存在差异。

两个标注模型保存为标准 Hugging Face BertForTokenClassification 目录，分别传递给 [public_ingest.library](../public_ingest.py) 的 `structure_model` 和 `entity_model` 参数。重排模型额外包含 ranker.json 和 rank_head.safetensors。可在工作台加载任意组合，例如加载三个独立训练的模型。

~~~bash
python launch.py --structure-model runs/structure --entity-model runs/condition --reranker runs/rank
~~~

以上命令仅启用本地阅览。在线问答还需要环境变量 `ZHIPU_API_KEY` 和启动参数 `--online`。启用后，智谱会收到用户问题、必要的上文和候选原文，可能产生费用。重排仅在使用混合候选的问答路径上运行，也可在本地单独调用。

~~~python
from training.reranker import LocalReranker

with LocalReranker("runs/rank") as model:
    passages = ["审核结果公示三日。", "自收到通知起七日内提出申请。"]
    order = model.rank("申请期限多久", passages)
    print([passages[i] for i in order])
~~~

`rank` 返回候选下标排列，`score` 返回未校准分数。该分数仅用于同一问题内排序。抽取的实体和重排结果都不能替代最终证据核验。

## 评估建议

按同一批未见文档比较全部关闭、单项开启和组合开启的版本。结构与条件分别统计类型及左右边界同时正确的精确率、召回率和 F1，结合文档层级恢复、条件保留、错误引用和入库耗时判断是否启用。重排同时记录原始顺序及重排后的 MRR、Hit@1、Recall@5、nDCG@5 和端到端延迟。这里的 Recall@5 以候选池内已标注正例为分母，无法测出召回阶段漏掉的证据。完整问答仍需对新文档独立验收。
