# 增量索引与文库快照

正常模式将派生数据保存在用户目录 `~/.zhangheng/cache/`。每次启动都重新核对文件内容。缓存用于复用计算结果，不会让已删除的文件重新出现在当前文库。

- 使用 `--temporary` 时不读取或写入持久索引缓存，临时索引和会话在正常退出后清理。
- 使用 `--no-cache` 可跳过索引缓存，适合核对全量重建结果。该选项不会删除已有数据，仍使用普通会话保存策略。
- 缓存包含未加密的文件名、文本、结构及可能启用的向量，不应共享、上传或提交。删除原文件不会自动清除旧快照。关闭所有实例后可以单独移除 `~/.zhangheng/cache/`，下次启动会重算。请保留相邻的历史和笔记目录。

## 哪些计算可以跳过

| 层级 | 判断依据 | 命中时的行为 |
| --- | --- | --- |
| 单个文件 | 文件名、原始字节 SHA-256、格式版本、两个可选 BIO 模型目录的内容摘要 | 读取标注和结构元数据，全部命中时跳过 BIO 模型加载 |
| SQLite 快照 | 按顺序排列的全部文档键 | 校验后复制到进程私有数据库，跳过逐文件写入 |
| 词法特征 | 文件来源、标题、正文与项目标识 | 复用规范化词项和词频，按本次文库的片段顺序装配内存倒排表 |
| BGE 向量 | 已校验的模型修订和文件摘要、同一文件内的有序输入 | 读取定长浮点数组及窗口所属位置，绑定到本次片段编号 |

新增、删除、改名或修改文件会重建本次 SQLite 快照。其他文件命中的结构与特征仍可复用。装配索引时按本次编号重新绑定章节、表头与交叉引用。快照命中也要读取原件、验证完整性、装配内存索引。启用 BGE 时仍需加载本地模型以编码新问题。启动耗时还受磁盘、文库大小和模型影响。

缓存对象使用含键的校验摘要，在同一目录内暂存并原子替换。缺失、截断或校验不符的对象会重算。对象没有使用 pickle。校验用于发现意外损坏，不能抵御可改写整个本地目录的恶意进程。请仅使用当前用户控制的存储目录。维护者调整解析、结构、词法规则或 SQLite 格式后应同步更新 [FORMAT](../zhangheng/cache.py)。

## 复核缓存命中

在仓库根目录执行以下离线示例，运行后自动清理。第一次测试冷启动，第二次只复用这一轮自己生成的缓存。

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from public_ingest import library

with TemporaryDirectory() as root:
    folder = Path(root)
    for n in range(2):
        start = perf_counter()
        store, idx = library(folder / f"run-{n}.db", cache_dir=folder / "cache")
        print(round(perf_counter() - start, 3), idx.cache_stats)
```

`documents_reused`、`documents_parsed` 按文件计数，`lexical_reused`、`dense_reused`、`dense_encoded` 按可检索片段计数。未启用 BGE 时，两个向量计数均为零。单个缓存对象写入失败时，`write_errors` 递增，已构建的工作索引仍可用。

运行 `python -m pytest -q tests/test_cache.py` 可核对完整重启、变更文库、模型内容变动、缓存损坏、并发构建和原文引用的行为。
