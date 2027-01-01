# Measure retrieval under load

[中文说明](#检索负载评测) · [Approximate search](ann.md) · [Vector cache](vector-cache.md) · [Support quality](support-benchmark.md)

How much time does retrieval spend looking up a selective code, reading an authorized vector matrix or merging both rankings? Use the same frozen SQLite file to compare configurations. All data is synthetic. The search methods, access predicates, FTS5 query, vector scoring and final ranking run inside the installed OmniMind service library. The runner makes local Python calls and needs no model or API key.

## Start with 10,000 authorized segments

Run from a [source checkout](../README.md#try-it-locally) with the project installed. Keep the Python environment, CPU allocation, BLAS thread count and host load fixed. Use a fresh fixture directory for each size and a new filename for each report.

~~~sh
python -m benchmarks.scale build work/scale-10k --rows 10000 --dimensions 64
python -m benchmarks.scale run work/scale-10k --output work/stream.json --cache-mb 0
python -m benchmarks.scale run work/scale-10k --output work/cached.json --cache-mb 64
python -m benchmarks.scale_compare work/stream.json work/cached.json
~~~

The comparison prints each metric in input order. It requires the same OS family, Python, SQLite, NumPy, fixture hashes, target list, modes, worker counts and number of calls. It exits with status 1 for any change to the ordered hit IDs. When intentionally evaluating approximate retrieval, add `--allow-rank-changes` and inspect `same_rankings` and `top1_hits`. Equal IDs say nothing about score differences. For a code comparison, run the same benchmark against each source tree and check `retrieval_sha256` and `lookup_sha256` in the reports.

## Scale up in stages

~~~sh
python -m benchmarks.scale build work/scale-100k --rows 100000
python -m benchmarks.scale run work/scale-100k --output work/100k.json
python -m benchmarks.scale build work/scale-1m --rows 1000000
python -m benchmarks.scale run work/scale-1m --modes lookup lexical --workers 1 4 8 --calls 48 --output work/1m-codes.json
python -m benchmarks.scale run work/scale-1m --modes dense hybrid --workers 1 --calls 4 --output work/1m-scan.json
~~~

Four calls are a resource check. Increase the count before interpreting tail latency. The default `--calls 24` means 24 timed requests **in total** per warm worker group, split across the workers. Use a multiple of four for exactly one negative per four requests. `--workers` accepts distinct counts from 1 through 8, each no greater than the request count. To take a longer sample, use at least 100 calls per group and repeat in reverse configuration order.

With `.[ann]` installed, `--engine usearch` requests an [approximate candidate graph](ann.md) with the minimum row threshold set to zero. Replaying starts with an empty graph directory. The first vector request includes construction. Subsequent modes may reuse those shards within a run. Check `ann_before_first` and `ann_bytes`. The runner requires shards to exist after a vector query. The retrieval engine can still fall back to an exact scan on individual requests.

| Dimensions | Raw float32 data per million vectors | Context |
| ---: | ---: | --- |
| 64 | 256 MB | Default, compact storage and concurrency probe |
| 768 | 3,072 MB | Same vector width as the local Gemma encoder |
| 3,584 | 14,336 MB | Same vector width as the E5 encoder |

These are decimal megabytes for the vectors alone. SQLite also stores documents, chunks, indexes, token positions and page slack. Allow room for the fixture, an additional working copy, temporary files and any graph. Copying and verifying the fixture can warm OS caches. Runs with high dimensions or many concurrent readers can use much more memory than the vector cache budget. Scale one parameter at a time.

## Protocol and interpretation

- `build` uses seed 20261231, up to 100 segments per document and one distinct code per public segment. It inserts short text, FTS5 terms and synthetic normalized vectors directly into a fresh index. There are no original files, attachments or enrichment jobs. `build_seconds` covers index construction and close, excluding the final file checksum. Do not use this as an upload or document ingestion rate.
- `run` checks the manifest and SHA-256 of a disposable copy before opening it. No live library or configured provider is used. The corpus digest covers the generated source records, FTS body terms and vectors. The file digest also captures the actual SQLite layout. Preserve the fixture for comparisons.
- The reader has one collection grant. A retired revision, a private collection and a separate tenant each contain the same two codes. One has a public counterpart. The other occurs only in those six control rows. Each call checks every returned ID, document, revision and collection. The runner stops on forbidden hits, incorrect literal sets, missed exact nearest neighbors for positive questions or inconsistent rankings between worker groups.
- `lookup` filters two tags and checks exact spelling. `lexical` searches the single code token. `dense` ranks vectors and `hybrid` combines both paths. Each query uses a limit of five. The vector for a matching code is identical to its indexed vector by construction. `top1_hits` measures recovery of this known target. `negative_empty` counts requests with no returned candidates for the restricted code. Dense and hybrid search may return accessible neighbors, even when the exact code is absent.
- Each mode opens a new library instance and checks its scope before measuring a single `first` call. This is a cold application cache, subject to any preexisting graph, OS file cache or process state. `warm` groups share this instance. The question-vector cache is disabled. The default exact vector cache budget is 64 MiB.
- A barrier releases a fixed number of worker threads. Each worker starts its next call after the last one completes. Latencies cover retrieval only. Throughput counts completed calls over the group wall time, including scheduling and result checks. P50 is the median. P95 uses nearest rank. The one-call summary is one observation.
- CPU time covers all threads in this process. Byte deltas use Windows process transfer counters or Linux process character counters when available. They include cached transfers. Other platforms may report null. Peak RSS is the process lifetime high-water mark through that group. Use separate processes for independent peak estimates.
- Compare these costs separately from real encoder inference, high-frequency natural language queries, media decoding, HTTP overhead and relevance on independent questions.

## 检索负载评测

上面的命令用同一份 SQLite 索引比较不同配置。默认测试 64 维合成向量，真实走编号查询、FTS5、向量检索、混合排序与权限过滤。每份文档最多 100 个片段，`--rows` 指可读的当前片段数。另有 6 条干扰记录，分别属于旧版本、无权访问的集合和另一租户。

先用一万条确认结果，再逐步放大到十万、百万。每次运行校验索引文件摘要，在独立副本中搜索。为避免覆盖旧数据，构建目录和输出报告都需要使用新名称，报告保存在样本目录之外。可以用 `--dimensions 768` 或 `--dimensions 3584` 测量更宽向量的存储成本。请为原始索引、副本、临时文件和可选图索引留足空间。

每种方式先打开新实例，检查可见范围，再单独记录首个请求耗时。操作系统缓存可能已预热。随后 1、4、8 个线程依次运行，每组总计 24 次，四分之一的查询只有权限外或过期的资料。第一条向量查询可能包含建图时间，后续方式可以复用图索引。只有 4 次请求时，P95 等于最大值。评估尾延迟前应增加样本并交换运行顺序。

重点查看首条命中数、无答案题返回空的次数、排名摘要、吞吐和 P95。进程读取量包含缓存命中，内存峰值是进程启动以来的最高值。编号与查询向量按同一规则生成，命中情况只用于核对检索路径。向量和混合检索可能在无答案时返回其他候选。这项测量不含模型推理、服务网络、上传解析和真实业务的语义质量。

## Windows replay on the same catalog

The [machine-readable runs](../benchmarks/results/scale) include fixture and query digests, source fingerprints, first-request times, peak process memory and the digest of the ordered results. They ran on one shared Windows machine with one BLAS thread per process. These figures exclude neural encoding. See the [model timing protocol](encoder-latency.md) for that cost.

The first pass used 64-dimensional synthetic vectors and 64 MiB of RAM cache. All eight paired settings, including the two extra million-row budgets, returned the same ordered results as the original implementation on these requests. Traffic from other programs varied. Even the unchanged identifier search exhibited timing drift. The faster sample at one setting cannot establish a general speedup.

| Current segments | 1 worker | 4 workers | 8 workers |
| ---: | ---: | ---: | ---: |
| [10,000](../benchmarks/results/scale/v0130-10000-lex.json) | 30.90 | 46.50 | 45.41 |
| [100,000](../benchmarks/results/scale/v0130-100000-lex.json) | 11.21 | 18.57 | 35.39 |
| [1,000,000](../benchmarks/results/scale/v0130-1000000-lex.json) | 14.43 | 22.04 | 19.17 |

Values are P95 milliseconds for literal lookup, 48 calls per group. The index holds short, distinct codes. Very common identifiers and long documents can require more work.

### Literal lookup with longer runs

The [0.39.0 code](https://github.com/lamp-agent/omnimind/tree/76f72ad24e328ae5bc80bb37216bb71b7d6c2216) ran on a shared Windows host with a Core i9-13900KF, Python 3.12.10, SQLite 3.49.1 and NumPy 2.5.5. Each size used one synthetic 64-dimensional fixture. Each process opened a private copy, ran one first query, then repeated the same schedule of 256 calls per group in the given worker order. The two numbers in each column are from the forward and reverse runs, in milliseconds.

| Rows and reports | First call | 1 worker P95 | 4 workers P95 | 8 workers P95 | Slowest warm call |
| --- | ---: | ---: | ---: | ---: | ---: |
| 10,000 · [1/4/8](../benchmarks/results/scale/lookup/10000-148.json) · [8/4/1](../benchmarks/results/scale/lookup/10000-841.json) | 2.92 / 3.33 | 2.70 / 2.59 | 15.91 / 20.76 | 18.50 / 18.85 | 76.59 / 61.51 |
| 100,000 · [1/4/8](../benchmarks/results/scale/lookup/100000-148.json) · [8/4/1](../benchmarks/results/scale/lookup/100000-841.json) | 2.73 / 2.75 | 3.90 / 5.07 | 16.01 / 27.56 | 20.83 / 24.46 | 63.06 / 89.29 |
| 1,000,000 · [1/4/8](../benchmarks/results/scale/lookup/1000000-148.json) · [8/4/1](../benchmarks/results/scale/lookup/1000000-841.json) | 3.25 / 2.87 | 5.67 / 3.31 | 16.49 / 15.45 | 21.12 / 27.89 | 106.62 / 119.01 |

All 18 groups found the expected top result on 192/192 positives and returned an empty list for 64/64 negatives. For a given size every group produced the same digest of ordered results. This times the literal lookup function on short, selective identifiers. It excludes process startup, HTTP, MCP, semantic retrieval and answer generation. The worker orders share the same queries, so a group is one replay of the schedule. The earlier version used fewer calls and different system conditions.

~~~sh
python -m benchmarks.scale build work/lookup-1m --rows 1000000 --dimensions 64
python -m benchmarks.scale run work/lookup-1m --modes lookup --workers 1 4 8 --calls 256 --output work/forward.json
python -m benchmarks.scale run work/lookup-1m --modes lookup --workers 8 4 1 --calls 256 --output work/reverse.json
~~~

0.39.0 在一万、十万和百万片段上各跑两轮，第二轮反转并发顺序。每组 192 次有答案的编号查询都把目标排在第一位，64 次无答案查询均返回空列表。百万片段、8 个线程的两轮 P95 分别为 21.12 和 27.89 毫秒。单次请求仍可能超过 100 毫秒。测试使用合成短编号，只测本地函数。普通语义检索的缓存需求可以在实际资料库上用 [cache-plan](vector-cache.md#估算向量缓存) 估算。

### One million segments and two run orders

Each entry below gives both warm P95 measurements in milliseconds. Each run used a new process, an initial query and 24 timed calls per mode. Run the first four configurations from top to bottom, then in reverse. The baseline is [v0.12.0](https://github.com/lamp-agent/omnimind/tree/v0.12.0) imported from a separate source directory while running the same benchmark script. Reports are numbered in execution order.

| Implementation | RAM / temporary file (MiB) | Dense | Hybrid |
| --- | ---: | ---: | ---: |
| [Baseline](../benchmarks/results/scale/paired-1m-1-old.json) · [reverse](../benchmarks/results/scale/paired-1m-8-old.json) | 64 / 0 | 8028, 4739 | 2185, 6272 |
| [RAM](../benchmarks/results/scale/paired-1m-2-ram.json) · [reverse](../benchmarks/results/scale/paired-1m-7-ram.json) | 256 / 0 | 135, 169 | 138, 298 |
| [Spill](../benchmarks/results/scale/paired-1m-3-spill.json) · [reverse](../benchmarks/results/scale/paired-1m-6-spill.json) | 64 / 192 | 355, 411 | 445, 466 |
| [Default](../benchmarks/results/scale/paired-1m-4-new.json) · [reverse](../benchmarks/results/scale/paired-1m-5-new.json) | 64 / 0 | 5294, 3771 | 5999, 2676 |

~~~sh
python -m benchmarks.scale build work/million --rows 1000000 --dimensions 64
python -m benchmarks.scale run work/million --modes dense hybrid --workers 1 --calls 24 --cache-mb 64 --output work/default.json
python -m benchmarks.scale run work/million --modes dense hybrid --workers 1 --calls 24 --cache-mb 64 --spill-mb 192 --output work/spill.json
python -m benchmarks.scale_compare work/default.json work/spill.json
~~~

All eight runs agreed on the rankings. The 64 MiB default still read 5.82 GB of vector and catalog data across 24 warm dense calls. The file-assisted run read 4.75 GB, and 256 MiB RAM reduced this to 20.4 MB. The initial dense query still took 2.5–3.9 seconds. The [cache guide](vector-cache.md) explains sizing. A million 768-dimensional vectors alone need about 2.87 GiB including sequence IDs. Both CPU time and transfer bytes grow with dimensionality.

### 怎样选择缓存

上表报告同一台 Windows 机器上的实测值。前一张表列出 1、4、8 个线程时精确编号查询的 P95。后一张表测百万条 64 维合成向量，每种方法单线程先测一次首查，再测 24 次，第二轮将配置顺序反过来。每次都会核对访问范围和结果顺序。首查仍然需要读完整个可见索引。允许内存常驻全部向量时延迟最低。内存受限时，可以启用临时文件来减少重复读取 SQLite 的开销。保持默认 64 MiB、不开临时文件时，大索引的长尾延迟仍然明显。语义模型的推理、长文档、实际媒体和网络往返需要另测。

### Wider vectors and simultaneous clients

The same exact engine handled 32 hybrid queries per worker group. This table reports warm P95 in milliseconds. The first two rows use vectors with the width of the Gemma index. All rows use generated data. Concurrent arrivals here are local worker threads.

| Segments × dimensions | RAM / file (MiB) | 1 worker | 4 workers | 8 workers |
| --- | ---: | ---: | ---: | ---: |
| [10,000 × 768](../benchmarks/results/scale/threaded-ram-10000.json) | 320 / 0 | 52.9 | 28.3 | 105.6 |
| [100,000 × 768](../benchmarks/results/scale/threaded-ram-100000.json) | 320 / 0 | 256.6 | 216.9 | 299.9 |
| [100,000 × 768](../benchmarks/results/scale/threaded-spill-100000.json) | 64 / 256 | 913.9 | 901.8 | 1960.0 |
| [1,000,000 × 64](../benchmarks/results/scale/threaded-ram-1000000.json) | 256 / 0 | 454.4 | 681.2 | 1458.7 |
| [1,000,000 × 64](../benchmarks/results/scale/threaded-spill-1000000.json) | 64 / 256 | 700.5 | 1137.0 | 1942.5 |

The temporary-file and all-RAM runs agree on every ordered result for paired configurations. Host noise and the short samples can invert adjacent worker counts. At eight workers the file-backed runs approached two seconds before model inference. Prefer keeping the working set in RAM for concurrent scans. Compare the [optional approximate index](ann.md) separately for workload-specific accuracy and first-use build time.

对于 10 万条 768 维向量，320 MiB 内存足够常驻。8 个线程同时查时，这一轮混合检索 P95 约 300 毫秒；改成 64 MiB 内存加临时文件后约 1960 毫秒。临时文件可以降低内存需求。在高并发场景中，要单独评估磁盘吞吐、建图成本和召回率。

## Exact candidates, ties and grouping

Version 0.19.0 made the exact cutoff deterministic. Equal scores at the boundary retain the lowest sequence IDs. Version 0.19.1 combines up to 16 blocks of IDs and scores before a partial selection and only sorts the final survivors. The grouping path considers up to 400 candidates per pass. The default evidence path in this panel uses 60.

Both versions used the same synthetic fixtures, 320 MiB of exact cache, a single reader and 32 warm requests per mode under Ubuntu 24.04 in WSL on the same shared i9-13900KF as the [graph comparison](ann.md#candidate-reranking-at-scale). Each pair lists the two P95 values in milliseconds, in chronological order within that version. The four launches used old, new, new, old order.

| Rows × dimensions and grouping | 0.19.0 dense | 0.19.1 dense | 0.19.0 hybrid | 0.19.1 hybrid |
| --- | ---: | ---: | ---: | ---: |
| [100k × 64, evidence](../benchmarks/results/scale/merge/scale-100000-evidence.json) | 18.5 / 19.7 | 26.9 / 18.4 | 29.7 / 26.0 | 19.2 / 16.1 |
| [100k × 64, document](../benchmarks/results/scale/merge/scale-100000-document.json) | 96.3 / 93.4 | 58.3 / 75.2 | 71.7 / 85.1 | 70.9 / 71.9 |
| [100k × 768, evidence](../benchmarks/results/scale/merge/wide-100000-evidence.json) | 97.9 / 97.1 | 298.1 / 103.4 | 221.8 / 88.2 | 133.8 / 73.3 |
| [100k × 768, document](../benchmarks/results/scale/merge/wide-100000-document.json) | 139.0 / 167.3 | 172.3 / 141.2 | 161.1 / 132.3 | 109.9 / 115.8 |
| [1M × 64, evidence](../benchmarks/results/scale/merge/scale-1000000-evidence.json) | 167.8 / 147.7 | 91.8 / 126.4 | 173.0 / 164.4 | 95.1 / 173.2 |
| [1M × 64, document](../benchmarks/results/scale/merge/scale-1000000-document.json) | 627.6 / 433.3 | 472.9 / 325.4 | 592.6 / 413.9 | 440.8 / 276.6 |

Every corresponding list of five IDs matched in order. For the million-row document trials the two new hybrid runs consumed 11.04 and 7.51 CPU seconds over 32 calls, compared with 14.54 and 11.14 previously. The 768-dimensional evidence trials had a slower dense tail. Shared-host noise was substantial. The changes do not guarantee a particular latency on another corpus or host.

To repeat, use the [paired runner](../benchmarks/ann_pair.py) with `--exact-only evidence` or `--exact-only document` and `--previous-src` pointing at the trusted [0.19.0](https://github.com/lamp-agent/omnimind/tree/d4381f54c6725fc9fab2d39a2f6b6ff5ba1fc56c) source directory. Keep the same `ann` environment for both versions.

百万条 64 维合成向量上，合并候选的改动降低了按文档检索的 CPU 开销。六组成对测试中，两种模式的前五名顺序都保持一致。10 万条 768 维向量查证据时，稠密检索一次出现 298.1 毫秒的 P95。请用真实维度和业务查询单独验收。

## Group lookup by candidate ID

The first grouping pass may need to distinguish 400 passages from one book from 400 different books. On SQLite 3.45.1 a `DISTINCT` query sometimes read every passage of each visible book to make this decision. Version 0.19.2 starts both group selection and evidence lookup at the candidate IDs. Both stages still apply the same visibility rules and operate in one snapshot. A [regression test](../tests/test_ann.py) counts SQLite instructions on a 25,000-row document, including two out-of-scope candidates. It covers whole documents and PDF pages.

The same exact-only document protocol ran in [0.19.1](https://github.com/lamp-agent/omnimind/tree/a64afa8b82c349c262c51d40ecb5ca04579d2c1a), 0.19.2, 0.19.2, 0.19.1 order. Each cell shows two warm P95 measurements in milliseconds, 32 requests per measurement. The queries use synthetic embeddings. The figures exclude model inference and network time.

| Rows × dimensions | 0.19.1 dense | 0.19.2 dense | 0.19.1 hybrid | 0.19.2 hybrid |
| --- | ---: | ---: | ---: | ---: |
| [100k × 64](../benchmarks/results/scale/group/scale-100000-document.json) | 64.1 / 49.6 | 24.5 / 31.5 | 63.9 / 54.9 | 25.8 / 50.3 |
| [100k × 768](../benchmarks/results/scale/group/wide-100000-document.json) | 81.2 / 99.9 | 66.3 / 78.7 | 91.2 / 141.7 | 98.8 / 88.3 |
| [1M × 64](../benchmarks/results/scale/group/scale-1000000-document.json) | 510.1 / 621.6 | 195.5 / 149.7 | 400.1 / 431.5 | 161.4 / 177.7 |

On every panel and mode all 160 top-five IDs stayed in the same positions. All 24 questions with a designated target retained it at rank one. The million-row hybrid runs took 4.34 and 4.16 CPU seconds, compared with 9.47 and 10.18 for 0.19.1. The 768-dimensional hybrid measurements overlap.

按文档或 PDF 页合并候选时，现在先查候选编号，再核对原件及权限。百万条 64 维合成向量上，32 次混合检索消耗的 CPU 时间由约 10 秒降到约 4 秒。每组前五名的编号与顺序保持一致。10 万条 768 维的两组混合检索耗时有重叠，无法据此推断所有维度都会同样加速。
