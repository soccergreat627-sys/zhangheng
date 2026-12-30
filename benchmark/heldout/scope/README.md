# 多轮文件定位专项

这套专项使用另外 16 份公开公文，核对助手在长对话中能否区分文件序号、消息轮次、条号与项号。4 个会话各有 21 轮、4 份不同文件。题面逐轮编写，交替使用书名、序号、前轮指代和改口。作答前预检时有一项在挂载索引中无法唯一定位，锁卷前改为同条另一项。全部 47 个有答案的问点均已核对原件位置。

## 重建

从仓库根目录执行。下载依赖和来源见[本批公报清单](../../gazette/scope/README.md)。本批使用自己的文件编号和独立目录。恢复程序复用[通用坐标读取与评分逻辑](../README.md)，离线检查来源散列、问题、引用和锁定的评分器。

```sh
python benchmark/gazette/restore.py --scope ../scope/docs
python benchmark/gazette/restore.py --scope ../scope/docs --check
python -m benchmark.heldout.scope.restore_cases benchmark/gazette/scope/manifest.csv ../scope/docs ../scope/run
python -m unittest benchmark.heldout.scope.test_scope
```

按[通用说明](../README.md)准备旧版工作树与模型。发布版在仓库根目录运行。下面是本地预检命令，实际付费对照需分别追加 `--online`。原始输入、索引和答卷请留在本地。

```sh
(cd ../zhangheng-base && python -m benchmark.heldout.replay base ../scope/docs ../scope/run --dense-path "$BGE" --scope)
python -m benchmark.heldout.replay new ../scope/docs ../scope/run --dense-path "$BGE" --model-dir "$MODELS" --scope
```

以下用 `base`、`new` 作为版本名。

```sh
python benchmark/heldout/score.py ../scope/run base new --check
python benchmark/heldout/score.py ../scope/run base new --out ../scope/run/summary.json
```

| 文件 | SHA-256 |
| --- | --- |
| `prompts.jsonl` | `4800a0f563703719bddde336311755d38ef2f1c3a3843e24971f0838100aa544` |
| 恢复后的 `questions.jsonl` | `88b1124fa54861579c05fa85f7ee0035f207d5943aa24239ac7f237dc6d2dd5c` |

## 如何解读

84 轮中有 18 次打开、31 次查条、16 次单问（含 10 次摘取分项）、15 次应澄清、4 次清除上下文。核对源文件时，单独看 `scope_correct`、`wrong_selection` 和 `wrong_citation`，再结合 `passed` 判断是否完成了用户要求。文件选对后仍可能漏答或引用不完整。

- `ordinal` 标记 17 次有效文件顺序指代。顺序按本次会话最近一次重置后明确首次打开的文件去重计算。切回旧文档查条不会改变次序。
- `turn` 标记 14 次有效轮次指代。每条用户消息算一轮，从 1 开始，包括未能回答的消息。目标由该轮用户实际指向的文件确定。即使系统先前选错文件，标准答案也不随之改变。
- `item` 标记 10 次只要求指定分项的提问。部分问题同时指定文件序号或消息轮次。要求引用完整分项正文，允许附项号，整条粘贴可能因未绑定到该项而失分。
- 越界序号、尚未出现的轮次、清除后的过往指代、两个未决目标等均要求澄清。清除记忆后，前文的文件顺序不可继续沿用。程序核实返回状态、范围及引用，不据此判断底层持久化数据是否已删除。

这些标签可以交叉。这里的会话仅覆盖文件定位与少量原文问答，不能外推复杂推理能力。只有 4 个会话，按会话重采样得到的区间也不宜用来推断生产错误率。
