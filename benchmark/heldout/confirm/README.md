# 第二批独立验证卷

这批使用另外 40 份公开公文，每个会话涉及 4 份文件。共 10 个会话，每段 31–41 轮，合计 357 轮、430 个有答案的问点。编题时按原文标注问题与目标片段，在运行前核对文档散列、段落地址和标签。预检时两段在挂载索引中无法唯一定位，分别在同一文件内改用其他段落，随后锁卷。这组分数不包含无法入库的那两段，评估入库覆盖率时应另计。

## 复原和复算

在仓库根目录运行以下命令。文档下载过程及依赖见[第二批公报清单](../../gazette/confirm/README.md)。本批的文档编号重新从 B001 起算，需使用独立的文档目录与作答目录。

```sh
python benchmark/gazette/restore.py --confirm ../confirm/docs
python benchmark/gazette/restore.py --confirm ../confirm/docs --check
python -m benchmark.heldout.confirm.restore_cases benchmark/gazette/confirm/manifest.csv ../confirm/docs ../confirm/run
python -m unittest benchmark.heldout.confirm.test_confirm
```

按[第一批的工作树准备方法](../README.md)把评测工具复制到旧版本，设置 BGE 和 MODELS 目录。以下是两版各自的本地预检命令。新臂的独立验证取自 `9e3bcbd`，请按第一批相同方式检出该提交并复制评测目录后在其中运行。当前发布版的重跑只作为回归。启动在线回放时分别追加 `--online`，这会发出数百次可能计费的智谱请求。务必使用专门的公开材料目录。运行离线消融时在当前发布版中操作，将第一批命令中的目录分别改为 `../confirm/docs` 和 `../confirm/run`，轮数改为 357。

```sh
(cd ../zhangheng-base && python -m benchmark.heldout.replay base ../confirm/docs ../confirm/run --dense-path "$BGE" --confirm)
python -m benchmark.heldout.replay new ../confirm/docs ../confirm/run --dense-path "$BGE" --model-dir "$MODELS" --confirm
```

公开文件只含问题、标签、来源标识、散列与行内坐标。恢复程序复用[第一批](../README.md)的按行取值、原文绑定和 SHA-256 校验逻辑，使用同一份冻结的 `score.py`。每份文件均在本机从原文复原答案，保留 UTF-8 与 LF 行尾。评分前需按上述说明准备各版本文档目录快照、索引行和完整答卷。以下版本名仅为示例。

```sh
python benchmark/heldout/score.py ../confirm/run base new --check
python benchmark/heldout/score.py ../confirm/run base new --out ../confirm/run/summary.json
```

| 文件 | SHA-256 |
| --- | --- |
| `prompts.jsonl` | `a6baab21d3f48f250cb0d01b7da5c1032d809c3d7db60a5b429f9f5782bd1614` |
| 恢复后的 `questions.jsonl` | `2ad2c94cf594df077d5f86c8055c2d0dd62ff5dc5a0a7cfe6d925fa2948759b9` |

## 题型和局限

全卷含 90 轮三问点、40 轮单问、120 轮查条、40 轮开档、40 轮缺证、10 轮清除记忆和 17 轮需澄清的问题。每个文件均含三问点。同一复合问题的三个目标片段在同一段中，涉及资格、主体、期限、审批阶段、材料名称、比例及行为条件。部分问题要求根据前轮切换适用条件。每轮的问法在测试之前确定，用户没有实时阅读和适配模型回复。

- `linked` 标记 24 次紧跟上轮、主题连续的问答。其中 18 次调整提问范围或前提，另标为 `revision`。另外 31 次查条改口记为 `correction`。
- `return` 标记 40 次回到先前文件。其中部分通过打开次序或标题片段指代文件，后续继续查问的轮次记为 `after_return`。
- 每个会话都要求清除记忆并在没有新文件的情况下再次提问，其中一半在会话中段执行清除。受测版本可以输出说明，评分按是否清除范围与返回状态判断。
- 逐项及整题按原文顺序、短答值、来源验证。文件、文本风格和三问点的数字占比与第一批不同，只在同批试题上配对比较。区间按整段会话重采样，样本只有 10 段，需要谨慎解释。公开后可用于复现和回归。
