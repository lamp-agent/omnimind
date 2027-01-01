# Exact vector search under a memory budget

On five English Finance EN questions, retaining the vector blocks that fit a **64 MiB** cache reduced the measured process read volume by **77.8%**. Both implementations returned the same ordered page IDs at every position through rank 100 on these questions. This small check measures the cost of retrieval. It provides no relevance score.

## Size an exact search

On the library host, set the same `OMNIMIND_HOME`, tenant and grants you will use for retrieval. Run the first command with the original cache settings. The second tries a different budget on paper. Omit `-c manuals` to estimate one search across all collections visible to this account.

~~~sh
omnimind cache-plan -c manuals
omnimind cache-plan -c manuals --cache-mb 64 --spill-mb 192
~~~

This command reads the current document counts and one authorized vector width in the same snapshot. It does not load a model, write cache files, change the service or initialize an empty directory. Run `omnimind verify` separately to check the full index.

| Output | How to use it |
| --- | --- |
| `memory_segments`, `temporary_file_segments`, `sqlite_segments` | Estimate how many vectors a repeat scan can read from each location. The first scan reads the full eligible set from SQLite. |
| `all_memory_mib` | Minimum whole MiB for these vector blocks alone. Leave space for everything else, including model weights, working buffers, originals and other search scopes. |
| `spill_mib_for_remaining` | Total temporary file budget needed after the chosen RAM budget. If `within_spill_limit` is false, some rows would still come from SQLite even at the 65,536 MiB file limit. |

Each block holds up to 1,024 rows. Each row uses eight bytes for its sequence ID and four per vector dimension. A block must fit as a whole. The estimate assumes one exact search scope, a consistent index, empty caches and enough disk space. It excludes approximate graphs, audio experts, page indexes and concurrent readers. A collection search and an all-collections search can occupy separate entries. Recheck after a large import.

### 估算向量缓存

先设置正式库的路径、租户和授权，执行上面的 `omnimind cache-plan`。可指定一个集合，也可以省略 `-c`，按当前账号能同时检索的所有资料估算。命令只读当前版本的资料计数和一条可见向量的宽度，无需加载模型。试算参数不会改变服务配置。检查整个索引请另用 `omnimind verify`。

以 [TeX 公开资料](public-support.md)为例，68,184 篇帖子分成 133,232 段，每段 1,536 维。默认 64 MiB 可以缓存 10,240 段，剩余 122,992 段每次仍需从数据库读取。

- 想让这一组向量全部留在内存里，看 `all_memory_mib`。本例为 782 MiB，部署时还要给模型、工作缓冲区和其他查询范围预留空间。
- 内存预算固定时，看 `spill_mib_for_remaining`。本例需要总计 722 MiB 的临时文件额度。每块最多 1,024 段，一个块只能完整放进内存或临时文件。若 `within_spill_limit` 为 `false`，临时文件调到上限也装不下剩余向量。
- 看 `sqlite_segments` 可以估计再次扫描时还有多少向量要读库。为零时，首查仍要读入数据。单集合与跨集合的查询可能分别占用缓存。近似索引、音频专用向量、页面索引和其他并发请求另计。

按实际可用资源设置下面的[缓存参数](#optional-temporary-blocks)，重启服务后复测。导入大批新资料后建议重新估算。

## What changed

The [ViDoRe Markdown runner](vidore-lexical.md) indexed 2,942 Finance EN pages as 15,827 chunks. Each local-v2 vector has 1,536 float32 values. Including one int64 sequence ID per chunk gives 97,367,704 bytes, or 92.857 MiB, of arrays for this scope. `OMNIMIND_CACHE_MB` limits these cached arrays. SQLite buffers, temporary query data and other process memory use additional space.

The [previous retriever](https://github.com/lamp-agent/omnimind/blob/08faab83713f898fc67d5e862cb84007c773562f/src/omnimind/retrieval.py) discarded the cached blocks when the complete authorized set exceeded its budget. On this catalog, SQLite also used a temporary B-tree to order rows containing vector payloads.

The [updated retriever](../src/omnimind/retrieval.py) filters authorized integer IDs first and then fetches vectors in sequence order. It caches a prefix of complete 1,024-row blocks and resumes at the first uncached sequence on later searches. A 64 MiB budget held 10 such blocks. A 128 MiB budget held the whole set, including the final shorter block. Each exact search still compares the query with every eligible vector.

## Measurements

Each row covers five questions and five methods per question, **25 calls in total per run**. The order was whole-page BM25, catalog lexical, dense, hybrid, then reciprocal rank fusion. The last step combines the existing BM25 and hybrid rankings. The cross-encoder was disabled. Each trial started with a fresh retriever. The workers shared the same prebuilt catalog.

| Implementation | Budget (MiB) | Arrays retained (MiB) | Read (MiB) | Written (MiB) | Forward (s) | Reverse (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Previous | 64 | 0.000 | 3,406.208 | 1,857.141 | 12.734 | 9.302 |
| Updated | 64 | 60.078 | 756.458 | 0.000 | 3.143 | 2.376 |
| Previous | 128 | 92.857 | 540.645 | 185.714 | 2.297 | 2.139 |
| Updated | 128 | 92.857 | 347.751 | 0.000 | 1.540 | 4.723 |
| Updated, cache disabled | 0 | 0.000 | 1,477.232 | 0.000 | 4.127 | — |

The forward worker ran the rows from top to bottom. A separate worker ran the first four rows in reverse order. Both orders gave identical read and write byte counts for each repeated condition. The cache-disabled row helps separate the effect of fetching IDs first from the effect of retaining vectors.

**Timing depended on run order.** At 64 MiB the updated path finished sooner in both runs. At 128 MiB the direction reversed. The updated 128 MiB trial ran first in the reverse worker, where its first question alone took 3.610 seconds. The operating system's file cache, first-use overhead and competing workloads were uncontrolled. Two runs on a shared machine cannot establish a stable speedup or production latency.

The worker sampled Windows [GetProcessIoCounters](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-getprocessiocounters) immediately before and after each call. The table sums the differences in [ReadTransferCount and WriteTransferCount](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-io_counters). These counters measure logical transfers by the process. Physical disk traffic can differ. Zero means the counter recorded no writes during those calls. One MiB is 1,048,576 bytes. Wall time uses `perf_counter`. Input loading, indexing, BM25 construction, retriever initialization, ranking checks and report writes are outside the measurements.

## Reproduce

Run from a Git checkout containing commit `08faab83713f898fc67d5e862cb84007c773562f`. The [diagnostic](../benchmarks/cache_io.py) verifies that commit's retrieval module by SHA-256 before loading it alongside the current implementation. It never switches the checkout. The [data loader](vidore.md) needs only the pinned corpus and query files. Skip the download command if they are already present.

```sh
python -m pip install -e . "pyarrow>=20"
python -m benchmarks.vidore_data work/vidore/finance_en --parts corpus queries --download
python -m benchmarks.cache_io work/vidore/finance_en work/cache-io/finance-run-1
```

Use a fresh output directory outside any existing catalog. The diagnostic builds one disposable local catalog, reuses it for both orders, removes it and leaves an aggregate `report.json`. The runner accepts no live catalog path. It reads no relevance judgments. The report provides raw bytes on Windows and `null` counters on other systems. Ranking and timing checks also run on other systems.

The original measurements used an existing isolated test catalog and the first five of 309 English rows in pinned Parquet order. We compared each ordered list against its matching list in the previously saved full run. The diagnostic checks all nine trials against each other and, for Finance EN, against the archived SHA-256 of the combined five-method, five-question rankings. Different numerical kernels can change close ties. A mismatch stops the run. The check covers 2,500 page positions per trial and provides no guarantee about the other 304 questions, different permission scopes or other datasets.

| Reference environment | Value |
| --- | --- |
| Host | Windows 11 x86-64, Intel Core i9-13900KF |
| Runtime | Python 3.12.10, SQLite 3.49.1, NumPy 2.5.5, PyArrow 26.0.1 |
| Previous retrieval module SHA-256 | `e53cfe79ff7a896ddfe70790c805974e51cb2c6aaea09a9619a24aabc60824d1` |
| Updated retrieval module SHA-256 | `659862d47e93c265cc2dc74a830c3393047a0ada340f24a9881d4db91b5f81d5` |
| Combined page rankings SHA-256 | `cef0639d21d4eb5bf93a81a48158b50a7cdb24da3a10d192bb001594c36d84e3` |

## 中文摘要

本次对照只覆盖 Finance EN 的前 5 个英文问题。五种方法各自的前 100 个页面及顺序与已保存的结果一致。64 MiB 缓存下，进程逻辑读取量下降 77.8%，正反两轮耗时都缩短。128 MiB 下两轮的耗时优劣相反。表中读写量来自 Windows 进程计数器，不能直接换算成物理磁盘流量。实验未读取相关性标注，也未评估全部 309 问的检索质量。

## Optional temporary blocks

When RAM cannot hold the complete working set, set `OMNIMIND_VECTOR_SPILL_MB` to the amount of temporary disk space to use (0–65536 MiB, default 0). The Windows launcher accepts `-VectorCacheMB` and `-VectorSpillMB`. These settings apply to exact dense and hybrid retrieval. The separate [text query cache](query-cache.md) only reuses embeddings of repeated questions.

- Estimate a full working set in bytes as **visible rows × (8 + 4 × dimensions)**. The in-memory prefix uses complete 1,024-row blocks. Allow one extra block when setting a split budget. Each library instance has its own budgets. Concurrent scans share those budgets, including blocks still being cached and blocks held by active readers. Working blocks for scoring, query results, SQLite buffers and model memory need additional space.
- A private temporary file under the library stores only sequence numbers and vectors after the memory prefix. Use trusted local storage and protect its permissions like the catalog. Closing the library stops new cache writes. Pending requests can finish against their own database snapshots. Files are released when the last reader or writer finishes and are excluded from backups.
- A damaged block, short write or full file budget falls back to the authorized SQLite snapshot. A new catalog identity, publication epoch or filter set cannot reuse a mismatched prefix. See the [one-million-row comparison](scale.md#one-million-segments-and-two-run-orders) before enabling spill.

### 限制内存和临时磁盘

精确向量检索默认使用 64 MiB 内存，不占用临时文件预算。可设置 `OMNIMIND_CACHE_MB` 和 `OMNIMIND_VECTOR_SPILL_MB`，后者最大为 65536 MiB。Windows 启动器参数为 `-VectorCacheMB` 和 `-VectorSpillMB`。例如，100 万条 64 维向量和序号约需 252 MiB；可以给 256 MiB 内存，也可以给 64 MiB 内存和 192 MiB 临时文件。模型、读请求和数据库还需要额外空间。

同一资料库实例的并发检索共用缓存预算。正在放入缓存的向量块和仍有读者使用的旧块都占用额度，直到释放为止。评分时用的工作块、查询结果和数据库缓冲区还需要额外内存。

临时文件和索引在同一私有目录下，包含向量和序号。关闭资料库后停止新增缓存，排队的请求仍可从各自的数据库快照读完。最后一个读写请求结束后，临时文件自动释放。备份不包含这些文件。文件损坏、空间不足或读取失败时，系统从当前请求有权访问的数据库快照接着读。不同授权范围、资料版本和筛选条件分开缓存。
