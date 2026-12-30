# 复原 40 份公报条文

`manifest.csv` 收录中国政府网《国务院公报》2024 和 2025 年共 25 期中的 40 份规章等文件，含 1,304 条、3,008 行、145,875 个汉字。每行列出编号、标题、输出文件名、[公报](https://www.gov.cn/gongbao/)原文与期次链接、目录题名、计数及 SHA-256。目录题名有时含颁布令信息。仓库不附正文。该批次独立使用 B001 到 B040 编号，请与其他批次分目录保存。

## 使用

在仓库根目录用 Python 3.11 或更新版本运行。建议使用虚拟环境。正文写入专用目录，请勿将下载结果提交到仓库。

```sh
python -m pip install beautifulsoup4 requests
python benchmark/gazette/restore.py --confirm ../work/confirm-docs --ids B001 B040
python benchmark/gazette/restore.py --confirm ../work/confirm-docs
python benchmark/gazette/restore.py --confirm ../work/confirm-docs --check
```

第一条下载命令仅验证两个来源，第二条补齐其余文档。脚本逐页访问官方 HTTPS 地址，不跟随跳转。已有同名文件只校验，不覆盖。网页有变化但条文哈希相同会提示，正文哈希不同则跳过该份并以非零状态退出。遇到网络故障可重试。`--check` 只校验选定清单中的本地文件，不联网，不检查额外文件。

## 提取范围

- 只选取正文容器中无表格、条号连续、含至少 12 条的文本页。在剩余候选中优先考虑长文和数字密集的段落，来源和版式均较集中。
- 读取 `#UCAP-CONTENT` 中的非空 `p`。从第一条向前保留紧邻的章、节、编标题，跳过颁布令和前言。自第 27 段起，遇以“附件”“附表”“附录”开头的段落即截断。附件、图表、版本效力及其他网页内容不在复原范围内。
- 去掉零宽空格，连续空白折叠为一个空格，段首段尾去空白。一段一行，UTF-8 无 BOM，LF 结尾。`sha256` 指 TXT 字节，`raw_sha256` 指 HTTP 解压后的 HTML 字节。`han` 统计 U+4E00 至 U+9FFF，`chars` 包含换行。
- 本工具仅复原已选定的语料，不复原历史库去重、题目生成或模型评分过程。公开后请将其作为固定回放集使用。读取历史政策原文时请核对官方页面和修订情况。
