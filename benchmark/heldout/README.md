# 公开公文的连续追问评测

这一页对应首次试验。第二次候选使用[另 40 份文件的独立验证](confirm/README.md)。发布版另有[16 份文件的范围验证](scope/README.md)。复现分两步。先按原件坐标恢复锁定的试题，再让待测版本分别作答。恢复和评分只依赖 Python 3.11 及以上版本的标准库，均不访问网络。

## 复原试题

下列命令从仓库根目录执行。公文恢复程序会访问中国政府网，所需依赖与提取范围见[公报清单说明](../gazette/README.md)。建议将恢复目录放在仓库外，并与私人资料隔离。

```sh
python benchmark/gazette/restore.py ../work/docs
python benchmark/gazette/restore.py ../work/docs --check
python benchmark/heldout/restore_cases.py benchmark/gazette/manifest.csv ../work/docs ../work/run
python -m unittest benchmark.heldout.test_heldout
```

本目录不附公文正文、答案、模型回执或会话记录。`prompts.jsonl` 每行保存原始问题、会话、轮次、分类、来源编号、正文 SHA-256 与引用坐标。用 `doc` 在 [manifest.csv](../gazette/manifest.csv) 查标题、网址、期次和文件名。无目标文件的澄清和重置轮留空。

每个 `spans` 元素是 `[line, start, stop]`。行号从 1 起算，后两项是该 TXT 原行中从 0 起算的 Unicode 码点偏移，左闭右开。校验整份 TXT 字节后再取原文，不能先替换空格或全角符号。查条轮将条号之后的正文做 NFKC 归一化并去除空白，其余问点按原样取值。段落地址取整行归一化、去空白后的 UTF-8 SHA-256。判卷时在当前目标文件中匹配唯一地址，无需预先知道索引分配的行 ID。

恢复程序会校验下列三个文件的 SHA-256。保留 UTF-8 无 BOM、LF 行尾。原件或评分代码变动时应单独建立新版，保留旧分数的复算入口。

| 文件 | SHA-256 |
| --- | --- |
| `prompts.jsonl` | `0d480f903fbc456dac8c72da0a02dc99e6987a3e2f8919aeece4e7048dd2cc1f` |
| `score.py` | `bd5f737a9c570f7f365877fbec1b3640b4d02972ec06840db667999e689a29b5` |
| 恢复后的 `questions.jsonl` | `3d09aeb86b20d0a910d26d4d09f56fa4241540547f3204edf07891cb5eb9c281` |

## 题目构成

24 个独立会话各 33–40 轮，共 870 轮。其中 96 份公报正文均有单问，45 份含三问点。编题者仅根据文档编写问点及答案片段，再通过固定随机种子混排查条、换档、改口、回到前文、无依据与重置等操作。每次问答只发送当前问题文本，不传入题目类型、目标文件、坐标和答案。各版本独立创建会话，同一会话按原顺序下发，无论上一轮回答是否正确。每段后续问题预先写定，无法根据回答实时改变追问策略。

| 类型 | 轮数 | 严格通过要求 |
| --- | ---: | --- |
| `open` | 106 | 在正确文件返回含可追溯摘录的概览，未调用问答模型 |
| `article` | 318 | 单段完整条款正文，原件坐标匹配 |
| `fact` | 96 | 单问点值与对应原文匹配 |
| `triple` | 180 | 同一段落三个问题均准确按序绑定并引用 |
| `missing` | 106 | 仍在正确文件，明确拒答且无引用 |
| `ambiguous` | 40 | 无明确目标，澄清且不带引用或文件范围 |
| `clear` | 24 | 清除范围、进入澄清状态，记录清除来源 |

共 954 个有答案的问点。题型、标签可能交叉。例如 `return` 标记回到此前文件的首轮，`after_return` 标记随后继续查问，`correction` 是条号改口，`redirect` 是撤回并改变问题。缺证轮以文中未出现的事项作负例，这一部分没有覆盖所有难以判断的近义或隐含条件。

## 在两个版本分别作答

发布时两版均使用固定 BGE 和 FlashX。新版另外需要[原始实训模型](../../docs/legacy.md)。只有公开代码时可以恢复语料和题目、测试评分器、运行旧版或自行训练，对自行训练模型的分数请单独标记。运行以下示例前先按[项目说明](../../README.md)安装依赖并下载 BGE。示例使用 Bash，两个检出目录共用同一个 Python 环境。

```sh
git worktree add --detach ../zhangheng-base 547add9
git worktree add --detach ../zhangheng-first 9ca151d
cp -R benchmark/gazette benchmark/heldout ../zhangheng-first/benchmark/
cp -R benchmark/gazette benchmark/heldout ../zhangheng-base/benchmark/
export BGE="$PWD/models/bge-small-zh-v1.5"
export MODELS="$PWD/models/previous"
(cd ../zhangheng-base && python -m benchmark.heldout.replay base ../work/docs ../work/run --dense-path "$BGE")
(cd ../zhangheng-first && python -m benchmark.heldout.replay new ../work/docs ../work/run --dense-path "$BGE" --model-dir "$MODELS")
```

这些命令只做本地预检。实际在线运行需在进程环境中设置 `ZHIPU_API_KEY`，并在两条 `replay` 命令各自末尾追加 `--online`。**这会向智谱发送公开问题、必要上下文及候选原文，涉及上千次请求，可能计费。** 请核对预算和服务并发限制。每个版本默认两个并行会话，可用 `--workers 1`。先确认没有同名答卷，脚本不覆盖现有答卷。输出含原件和请求内容，请留在本机。

测试按固定随机种子重排会话，两版以相反方向遍历这份会话列表，单个会话内严格串行。应用正常的问答路径不自动重发付费调用。评测客户端仅在收到 HTTP 429 或 503 时退避重试，最多额外三次，保留失败与实际等待。实测调用量请以记录的回执和计量核对。

## 离线对比

在本地作答后，运行目录应同时含有 `questions.jsonl` 和每个版本的三个文件。以下以 `base`、`new` 为例，版本名可以更换。

| 每版文件 | 内容 |
| --- | --- |
| `base.catalog.json` | 目录列表，每项含 `title`、`project`、`raw_sha256`。这里的散列是读入 TXT 的字节散列，对应清单中的 `sha256` |
| `base.index.jsonl` | 每行一个索引段落，包含 `id`、`project`、`text`、`source`、`version`、`locator` |
| `base.jsonl` | 每行一个题号 `id`、未改写的返回对象 `run`、实测 `wall_ms`、异常类别 `error`。可选 `shown` 仅存本轮提交给问答模型的用户消息体，不记录密钥或请求头 |

```sh
python benchmark/heldout/score.py ../work/run base new --check
python benchmark/heldout/score.py ../work/run base new --out ../work/run/summary.json
```

`--check` 可在作答前验证挂载文档及 954 个问点坐标。正式评分需要每版覆盖同一组题号，对重复或缺失记录报错。异常应保存 `run=null` 与异常类型，计入总轮数。每版另写 `*.graded.jsonl` 供逐轮核查，请保留在本地。

- `passed` 要求正确文件、可追溯引用、状态与该题全部检查通过。原文引用按行末 `[n]` 解析，丢弃生成的问点标签。一个来源可以复用，三个值必须依次对应。非查条单项以 48 个字符与答案长度两倍加 12 中的较大者为长度上限，同一短答串入其余问点的目标值也计错。允许附带少量其他原文，不能验证给出的简短数值是否出自同段所有相同数值中唯一正确的位置。
- `points` 和 `point_hits` 聚合每个有答案的问点。它们和 `passed` 都按原文核验，合法改述、数字格式变换和答案合并可能失分。对程序评分有争议的情况建议另做独立盲评。
- `wrong_selection` 统计选中错误文件的轮次，没选中任何文件另看 `scope_correct`。只要任一引用跨出目标文件，该轮计一次 `wrong_citation`。明确拒答与要求澄清、异常、校验未通过分开统计。
- `all_at_5`、`recall_at_5`、`mrr` 使用该轮最后一次返回的排序列表，未检索的可答轮按零计。三问的三个值共享一个段落地址。`shown_n` 只核实请求中能找到所有参考值，可能撞上其他段落的同值，不能说明模型看到完整适用条件。条件子集仅用于诊断。
- `p50_ms` 和 `p95_ms` 取非错误轮的实测耗时，使用最近秩分位数。`model_p50_ms` 和 `model_p95_ms` 对模型调用次数大于零的轮次单独计算。模型报告的调用数及 Token 消耗是可见量，未报告的费用不补估。
- `paired_ci95_pp` 对整题通过率差异按会话成对有放回重采样 10,000 次，单位为百分点。同一文件可能分布在多个会话，区间没有控制文件间的相关性。样本来源集中、题型配比固定，不宜外推真实生产流量。

## 冻结上文做局部消融

完成评分后，使用当前批次的候选版工作树重建临时文库并逐轮写回已保存的真实回答。关闭重排只改变本轮检索，不会改变后轮看到的历史。关闭意图分类器只重放到路由和拆分阶段。此过程不调用线上模型，无法测出假设修改后生成答案或多轮累计误差的变化。

```sh
cd ../zhangheng-first
python -m benchmark.heldout.ablate --docs ../work/docs --models "$MODELS" --dense-path "$BGE" --cache ../work/run/storage/new/cache --runs ../work/run/new.jsonl --index ../work/run/new.index.jsonl --output ../work/run/ablation.jsonl --no-intent --verify-ranker --expected-turns 870
python -m benchmark.heldout.diagnose ../work/run ../work/run/ablation.jsonl ../work/run/grades.csv
```

`diagnose` 输出的 CSV 仅包含题号、类别、数值和布尔判定。候选池指标使用最后一个排名列表，NDCG@5 以去重后的目标段为二元相关项。路由阶段的 `project` 表示单一候选文件，概览和直查分别记在 `overview` 和 `direct`，与最终回复的会话范围是不同阶段的统计。

## 新增独立试题

公开后此卷适合固定回归。要测试新文档上的迁移能力，另选来源，去除与开发集和旧试卷近似重复的文件，并在作答前冻结代码、文档、试题和评分器。不要用上次模型的答案来定下次的标签。

`generate.py` 可将新的独立标注混排为连续会话。输入目录为每段一行的公开 TXT，每个文件至少一项标注，标注 JSONL 需包含 `title`（文件名去扩展名）、`article`（条号）、`row`（按上文算法得到的段落地址）、`question`、`values`（按提问顺序排列的一个或三个不同原文片段）。每条标注独占一段。另需为每组问题预留三条不重叠的完整单段条款。生成后应独立复核问题、改口后的指代、缺证判断与引用位置。冻结题集的逐字节恢复请使用 `restore_cases.py`。

```sh
python benchmark/heldout/generate.py ../fresh/docs ../fresh/points.jsonl ../fresh/questions.jsonl --sessions 24
```
