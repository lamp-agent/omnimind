# 真实技术提问检索 · Community support retrieval

[English](#community-support-retrieval) · [工单验收](tickets.md) · [评测代码](../benchmarks/public_support.py) · [数据加载与抽样](../benchmarks/public_support_data.py)

一位用户用新的措辞描述 TeX 排版问题，资料库里已经有人问过同样的问题。给系统原始提问后，前十条结果能否找回社区标注的重复帖子？

[CQADupStack 原始论文](https://eltimster.github.io/www/pubs/adcs2015.pdf)介绍了社区用户如何标注重复问题。[标注质量研究](https://eltimster.github.io/www/pubs/sigir2016-webqa.pdf)解释了这些判断可能不完整。本评测只用 [BEIR 的 TeX 子集](https://huggingface.co/datasets/BeIR/cqadupstack)和[官方测试相关性标注](https://huggingface.co/datasets/BeIR/cqadupstack-qrels)。共 68,184 条历史问题、2,906 个英文测试查询和 5,154 个正例配对。每个查询至少有一个正例。它可以检验真实措辞下的检索，无法评估答案质量、无答案时的误答率或人工客服节省的时间。

## 数据准备

在已安装本项目的 Python 3.11 或更新版本环境中准备 PyArrow，数据读取使用 PyArrow 26.0.1 验证。仅下载下表的三个文件，保留文件名，放在同一目录。默认目录为 `work/public-support`。评测程序只读本地文件，先核对完整 SHA-256，校验通过才解析文件。保持原始字节和换行符。

| 固定文件 / Pinned file | Bytes | SHA-256 |
| --- | ---: | --- |
| [corpus-00000-of-00001.parquet](https://huggingface.co/datasets/BeIR/cqadupstack/resolve/e84b7220ce5a4e6c49aeb568983b0ec5a7584c2c/tex/corpus/corpus-00000-of-00001.parquet) | 44756206 | `8a74ec254c98f6f10fbf593612c9eadc94bce735628c6b45a309a8376ba8a012` |
| [queries-00000-of-00001.parquet](https://huggingface.co/datasets/BeIR/cqadupstack/resolve/e84b7220ce5a4e6c49aeb568983b0ec5a7584c2c/tex/queries/queries-00000-of-00001.parquet) | 117655 | `56cd33284d76af58153f5ad3a21f21bbf8d0a49bc579cb521bea51174cc585bb` |
| [test.tsv](https://huggingface.co/datasets/BeIR/cqadupstack-qrels/resolve/13595a9f221256a9a21e91c8b0fed3563382b6a7/tex/test.tsv) | 80904 | `ec6952e95a549782a8d3b304ef0effaf12f24c567a7cbc0ae9f6d6328a43ff04` |

原始帖子可能含用户自行填写的个人信息。资料库会保留原文和检索索引。请将数据目录及其备份保存在受控位置，仅分享汇总报告。报告中不包含原文、作者、用户问题、单条帖子编号或本地路径。

## 离线复测

从仓库根目录运行。第一次可先用 `--check-data` 核对文件及抽样信息，跳过建库和检索。

~~~sh
python -m benchmarks.public_support --check-data
python -m benchmarks.public_support --output work/public-support/small.json
python -m benchmarks.public_support --corpus full --index-only
python -m benchmarks.public_support --corpus full --queries sample --output work/public-support/full-128.json
python -m benchmarks.public_support --corpus full --queries all --cache-mb 1024 --output work/public-support/full-all.json
~~~

| 语料 / Corpus | 查询 / Queries | 文档 | 问题 | 正例配对 | 用途 |
| --- | --- | ---: | ---: | ---: | --- |
| `sample` | `sample` | 2,048 | 128 | 171 | 快速复测，保留所选问题的所有正例，其他候选较少 |
| `full` | `sample` | 68,184 | 128 | 171 | 在原始规模下对照相同的 128 个问题 |
| `full` | `all` | 68,184 | 2,906 | 5,154 | 完整 TeX 子集 |

前两种方案共享查询，后两种共享索引。完整查询包含抽样的 128 题，三份报告不能相加。抽样得到的数值不能和全量榜单直接比较。完整 TeX 成绩也只覆盖 BEIR CQADupStack 十二个社区中的一个。

默认给向量缓存 256 MiB。全量示例把 `--cache-mb` 设为 1024，以容纳更多向量。报告保留实际配置。每个问题分别比较混合检索与关键词检索的 nDCG@10，按问题有放回地抽样 10,000 次，报告均值差和 95% 分位数区间。语料和标注固定，相关问题可能影响区间的解释。

**断点续建。** 资料库保存在数据目录的 `indexes` 下。每个语料范围和模型配置使用独立目录。加入 `--index-only --max-new 100` 可限制本次最多新建 100 条。中断后重跑同一命令，已提交的文档按原顺序、来源、权限、版本、文件摘要与当前输入核对后续建。完整入库后会再检查原件、索引条目和向量。路径被占用或内容不一致时先检查原因。若需新建，请把三个原始文件放在独立目录，用 `--data` 指向该目录。检索阶段中断后复用索引并从第一题重测。

**可选模型。** 默认使用本地 CPU 特征编码器。已安装 [Gemma 依赖和本地模型](gemma.md) 时可运行下列命令。模型须预先备好。程序忽略继承的 OmniMind 模型和网络服务设置，并开启推理库的离线模式。下例使用支持 BF16 的 CUDA 设备。

~~~sh
python -m benchmarks.public_support --encoder gemma --gemma-path models/embeddinggemma-2 --device cuda --dtype bfloat16 --output work/public-support/gemma-small.json
~~~

## 在完整语料上比较 Gemma 重排与候选复用

下面两项实验都用完整的 68,184 篇帖子，先查固定的 128 题。把 `--queries sample` 换成 `--queries all` 可测全部 2,906 题。保持数据目录、语料范围、Gemma 权重、设备和精度一致，即可复用同一份已核验的索引。两项实验分开运行。重排需要另备[固定版本的 ONNX 文件](rerank.md)。

~~~sh
python -m benchmarks.public_support --corpus full --queries sample --cache-mb 1024 --encoder gemma --gemma-path models/embeddinggemma-2 --device cuda --dtype bfloat16 --compare-rerank models/reranker --rerank-budget compact --output work/public-support/gemma-compact-128.json
python -m benchmarks.public_support --corpus full --queries sample --cache-mb 1024 --encoder gemma --gemma-path models/embeddinggemma-2 --device cuda --dtype bfloat16 --compare-repeats --output work/public-support/gemma-repeats-128.json
~~~

**重排是否值得启用？** 同一问题先后做两次混合检索，每题交换先后顺序。两次都要编码查询，关闭查询向量、候选分数和重排分数缓存。只有一次用单线程 CPU ONNX 重排。Gemma 的设备记录在 `device`，重排设备记录在 `reranker.device`。每篇帖子先取一个代表片段。`compact` 最多为 12 个片段打分，每对最多 192 个词元。改用 `--rerank-budget full` 或省略该参数，最多为 24 个片段打分，每对最多 384 个词元。

**怎样看得失？** `paired_hit_changes` 标出基线 `baseline` 和对照方法 `comparison`。对 `hit@1` 和 `hit@10` 分别核对四类题数。只有对照方法命中计入 `gained`，只有基线命中计入 `lost`，两者都命中计入 `both_hit`，两者都落空计入 `both_missed`。四项之和等于题数，前两项之差为净增。仅改变前十顺序也会增加 `changed_top_ten`。普通检索和重排报告中的 `rankings_sha256` 按问题顺序核对每种方法的前十文档编号及其顺序。对照不同重排配置时，先检查面板和未重排一侧的摘要是否相同。

`reranked_minus_hybrid_ms` 先按题计算重排检索用时减去普通混合检索用时，再报告均值和 10,000 次按题重抽样的 95% 区间。两边都计入完整检索，预热和单独回查原文除外。普通三路评测的 `hybrid_minus_lexical_ms` 相应比较混合检索和关键词检索。旧报告缺少的配对字段无法从总命中数或两个 P95 还原。

**候选复用能省多少时间？** `--compare-repeats` 关闭重排。Gemma 的向量和混合检索先用一次不计时的查询填充 4 MiB 查询向量缓存和一条候选记录。随后两次计时都复用该向量，分别重新扫描或复用候选分数。程序逐次核对编码器调用次数和候选缓存命中情况。结果只表示已有查询向量时的耗时。原有 `local` 方案保持查询向量缓存关闭，计时包含本地编码。关键词检索始终无需编码。

## Community support retrieval

This experiment asks the normal OmniMind library to find earlier questions marked as duplicates of real user questions on the TeX community forum. The [original dataset](https://github.com/D1Doris/CQADupStack) is represented here by the [BEIR](https://github.com/beir-cellar/beir) TeX test collection. Missing judgments can include unmarked duplicates. Every query has a known positive. The task measures retrieval only.

Use a project checkout with PyArrow 26.0.1. Save the three linked files above, unchanged, under `work/public-support` or pass their directory with `--data`. Run the commands above for the small panel, full corpus with the same queries, or full TeX test set. The optional Gemma profile requires local weights and the project's Gemma dependencies. The default needs no model downloads. The persistent catalog includes original text and derived vectors. Keep it local and share only the aggregate reports.

### Frozen protocol

The following protocol describes the three-mode run without a `--compare-*` option.

1. Verify all three SHA-256 values and the binary relevance judgments. Query and corpus IDs must be disjoint. No titles, labels or forum tags are added to queries. Use the original English query text.
2. Sort IDs by the raw SHA-256 bytes of the UTF-8 string `omnimind-beir-tex-v1/query/{id}` for queries or `omnimind-beir-tex-v1/document/{id}` for posts. The sample queries are the first 128. Include their complete set of judged positives in the small collection, fill to 2,048 in document hash order, then sort the combined collection in that same order. Report order fingerprints over compact JSON lists of document IDs and of query IDs paired with their lexicographically sorted positive IDs.
3. Index each post once through `KnowledgeBase.ingest`. Each text file consists of the original title, two LF characters and the body. The catalog title is a constant `Q`. Use normal text segmentation, current revisions and exact vector scoring. Disable query embedding reuse, reranking, enrichment and external encoders. Documents, queries and judgments come only from TeX.
4. Use `KnowledgeBase.search` with document grouping and a limit of ten. Rotate the order of lexical, hybrid and dense search across queries. Same collection and read-only principal for each mode. Verify every returned document belongs to the current authorized collection and reopen each nonempty ranking's first citation. Test a reader from another tenant and one from another collection. Each must fail to open the probe citation and receive empty results on the probe query in all three modes.
5. Compute unweighted means over all selected queries, including empty rankings. Report the fraction with a judged hit at rank one or within ten, the proportion of each query's known positives found within ten, reciprocal rank of the first positive within ten and binary nDCG@10. For nDCG, each positive at one-based rank `r` contributes `1/log2(1+r)`. Normalize by an ideal list containing up to ten known positives. Absent judgments contribute zero. The paired counts compare hybrid and lexical nDCG on each query. The 95% percentile interval resamples the paired differences by query, with replacement, 10,000 times using NumPy default_rng with seed 20261231. It conditions on this corpus and set of judgments.
6. Report local search latency as median and nearest-rank P95 milliseconds per method. Include one call per query and mode without a separate warm-up pass. Reopening evidence, scoring, permission probes and indexing are outside the timed search. The index timing includes resume validation and final verification in **this invocation**. It can be much shorter when an index already exists.

### Paired comparisons with Gemma

The two Gemma commands above use the full corpus and 128 questions. Change `--queries sample` to `--queries all` for the complete panel. Both can reopen the same verified index when the data directory, corpus, model, device and precision match.

With `--compare-rerank`, both local and Gemma runs alternate two hybrid searches per question. The query vector, candidate and reranker score caches are off. One arm adds the pinned single-thread CPU ONNX reranker, even when Gemma uses CUDA. Each document contributes its best passage before reranking. Use `compact` for up to 12 passages and 192 tokens per pair, or `full` (default) for 24 passages and 384 tokens. Current reports record one untimed warm-up per arm in `warmup_per_method`. Earlier reranking reports without that field used no separate warm-up.

For each rank cutoff, `paired_hit_changes` counts questions where only the comparison found a positive (`gained`), only the baseline did (`lost`), both did (`both_hit`) or neither did (`both_missed`). A reordered list counts toward `changed_top_ten` even if its membership stays the same. `rankings_sha256` uses the ordered pairs of question ID and ordered top-ten post IDs for each method, hashed as compact JSON in panel order. Check both the panel and the control digest before comparing budgets. The mean and 95% interval in `reranked_minus_hybrid_ms` or `hybrid_minus_lexical_ms` use 10,000 resamples of per-question differences in wall time. Aggregate hit rates and P95 values in earlier reports cannot recover these paired statistics.

With `--compare-repeats`, both timed Gemma searches use the query vector cached during priming. Only candidate reuse differs. Check `query_cache_mib` and each mode's `query_encoder_calls_per_timed_search`. Both Gemma arms require zero additional encodes. The local-v2 protocol retains one encode per timed dense or hybrid search. Lexical calls never encode a query. Reranking is off for both encoders in this comparison.

### Reference fingerprints

| Panel | SHA-256 |
| --- | --- |
| 2,048 documents | `c0744a94fd1a6b0e73539437cc48b82a0dfba84d33ea1e5a7f38efb5dff859de` |
| 68,184 documents | `38090b672479523624e834ee0b9a5f988926b23a916148b5f09bd6bcc027e2b5` |
| 128 queries and labels | `b83dcf102bc823132dc83fe55d0777a5da6cae619538545e26ab06a8c9091920` |
| 2,906 queries and labels | `46d5a5111b440468945973199dd927b89a817ad87ede1dd1e85ed4fd97423294` |

## Independent references · 外部对照

Compare only the **full 68,184-post, 2,906-question** results to this [fixed MTEB snapshot](../benchmarks/results/tex/public-references.json). The [original MTEB dataset](https://huggingface.co/datasets/mteb/cqadupstack-tex/tree/46989137a86843e03a6195de44b09deda022eec7) and the BEIR files above match on each document ID, title and body, each query ID and text, and all 5,154 judgments. The TSV files have identical bytes. The check also verifies the JSONL judgments.

The [offline extractor](../benchmarks/public_support_references.py) reads the Git tree, verifies the manifest and each result blob, then checks the dataset revision and the English test score. Of 245 task files, 40 have another or missing revision and two use an older format without the required metadata. The remaining 203 records cover 201 model paths and include two extra experiment configurations. The median nDCG@10 over records is 0.28135. This is a snapshot of submissions, with differing versions of MTEB, training data, prompts, inputs and inference budgets.

- [BM25S](https://github.com/embeddings-benchmark/results/blob/b9df48520a98155dbc202d704c858a44e55c542d/results/mteb__baseline-bm25s/0_1_10/CQADupstackTexRetrieval.json) reports 0.24397. OmniMind lexical search scores chunks and groups them by source. BM25S and the built-in lexical search use different pipelines.
- The highest retained [record](https://github.com/embeddings-benchmark/results/blob/b9df48520a98155dbc202d704c858a44e55c542d/results/mongodb__voyage-3-m-exp/1/CQADupstackTexRetrieval.json) is 0.62953. The [Voyage model card](https://huggingface.co/MongoDB/voyage-3-m-exp) describes training on MTEB training splits, task prompts and retrieval without titles. The snapshot does not establish an open-weight or zero-shot ranking.

To reproduce the snapshot, keep a local copy of [the pinned results commit](https://github.com/embeddings-benchmark/results/tree/b9df48520a98155dbc202d704c858a44e55c542d) with its trees and all `CQADupstackTexRetrieval.json` blobs. Save `queries.jsonl`, `corpus.jsonl`, `qrels/test.tsv` and `qrels/test.jsonl` from the MTEB dataset link above under `work/tex-reference`. Leave the BEIR files under `work/public-support`. Run the following command with PyArrow and Git available.

~~~sh
python -m benchmarks.public_support_references --repo /path/to/results --mirror work/tex-reference --output work/public-tex-references.json
~~~

外部对照只用于全量语料和全部问题。按 ID 逐条核对后，两套数据的标题、正文、问题和标注全部相同。快照里 245 个文件有 40 个版本不同或缺失、2 个缺少所需元数据，保留 203 份记录，涉及 201 个模型目录。BM25S 的 nDCG@10 为 0.24397，记录中位数为 0.28135，最高记录为 0.62953。训练集、输入格式、提示词和计算量存在差异。抽样结果不参与这项对照。

## Results on the full collection · 全量结果

[0.15.0 report](../benchmarks/results/public-support.json) · [Source](https://github.com/lamp-agent/omnimind/tree/2c01c1e8d3df447f85b8a62d537b3d02d5c48b6a) · 68,184 posts · 133,232 segments · 2,906 questions

| Method | Hit@1 | Hit@10 | Recall@10 | MRR@10 | nDCG@10 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Lexical | 18.55% | 34.48% | 29.86% | 0.23639 | 0.23669 |
| Local dense | 13.32% | 26.84% | 22.18% | 0.17437 | 0.17172 |
| Local hybrid | 19.89% | 36.30% | 31.43% | 0.25012 | 0.24943 |

The first ten results include at least one judged duplicate on **1,055 questions** with local hybrid search and **1,002** with lexical search. On nDCG@10, hybrid wins 278 comparisons, loses 91 and ties 2,537. The mean gain is **0.01274** with a paired 95% interval of **[0.01008, 0.01540]**. The hybrid score is above the BM25S reference and below the median in the snapshot above. Unjudged posts count as nonrelevant.

The index was built on Windows and reopened and verified on Ubuntu 24.04 under WSL on the same i9-13900KF. Search used Python 3.12.3, SQLite 3.45.1, a 1,024 MiB vector cache and the built-in CPU encoder. The report records a verification of all 68,184 existing documents, with zero new documents. Do not use its index time as the cost of building an empty library.

按前十名是否出现已标注的重复问题计算，混合检索比关键词检索多命中 53 题，首位命中从 539 题增至 578 题。还有 1,851 题在前十找不到已标注的重复问题。混合检索的 nDCG@10 超过上面的 BM25S 参考值，低于收录记录的中位数。这里衡量的是原帖检索，无法据此推断解决工单的比例。计时从已有索引开始，建库时间需单独测量。

## Gemma on all 2,906 questions · Gemma 全量检索

[0.47.0 report](../benchmarks/results/tex/full-gemma.json) · RTX 4090 · WSL Ubuntu 24.04 · BF16 · 1,024 MiB vector cache

| Method · 方法 | Hit@1 count | Hit@10 count | Recall@10 | nDCG@10 | P95 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Lexical · 关键词 | 539 | 1,002 | 29.86% | 0.23669 | 74.93 |
| Gemma dense · 向量 | 589 | 1,280 | 38.09% | 0.28268 | 140.94 |
| Gemma hybrid · 混合 | 676 | 1,364 | 40.92% | 0.30996 | 198.18 |

The corpus, query order, judgments and lexical scores match the local run. Against lexical search in this run, Gemma hybrid won 768 questions on nDCG@10, lost 278 and tied 1,860. The mean gain was 0.07327 with a paired 95% interval of [0.06324, 0.08332]. This score exceeds the reference median of 0.28135 and trails the highest record of 0.62953. The index resumed from 250 posts and added 67,934. Compare latency only within this run.

相同的 2,906 题里，Gemma 混合检索在前十条找到标注帖的有 1,364 题，仍有 1,542 题未命中。默认本地混合检索命中 1,055 题。两次测量使用不同的编码器和设备。表内的 198 毫秒是一次检索的 P95，不含建库、生成答案和网络传输。

~~~sh
python -m benchmarks.public_support --corpus full --queries all --cache-mb 1024 --encoder gemma --gemma-path models/embeddinggemma-2 --device cuda --dtype bfloat16 --output work/public-support/full-gemma.json
~~~

## Reranking 2,906 questions · 全量重排

[Reproduction code for 0.38.0](https://github.com/lamp-agent/omnimind/tree/b55d33c586d67cc085b2f846e234dff5651b35c6) · [Model files and limits](rerank.md#choose-a-reranking-budget) · [Full compact report](../benchmarks/results/tex/full-compact.json)

The same question goes through local hybrid retrieval twice. The second stage runs on one arm only. The program alternates which arm runs first. Both return ten documents. With `compact`, the cross-encoder can score up to 12 **segments** with 192 tokens per pair. The reports use the same document, question and judgment digests as the full collection above. The control reproduces all five hybrid metrics. Each time below covers the entire search, on a shared i9-13900KF running Ubuntu 24.04 under WSL with a 1,024 MiB vector cache and one ONNX CPU thread.

| Search | Hit@1 | Hit@10 | Recall@10 | nDCG@10 | Median | P95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Local hybrid | 578 | 1,055 | 31.43% | 0.24943 | 217 ms | 314 ms |
| Hybrid + compact | 658 | 1,069 | 31.90% | 0.26716 | 1,354 ms | 1,855 ms |

The compact run improves nDCG@10 on 326 questions, reduces it on 179 and ties on 2,401. The paired gain is **0.01773** with a 95% bootstrap interval of **[0.01260, 0.02299]** over 10,000 resamples. Hit counts are totals, so the differences reflect net changes. Even after reranking, 1,837 questions have no judged duplicate in the first ten.

在 68,184 篇帖子上，轻量重排让首条命中的题数净增 80，前十命中净增 14。候选片段最多取前 12 条，每对最多 192 个词元。前十落空时，更需要改善第一轮检索。需要快速浏览多个候选时，先用混合检索。只展示首条结果时，可以用自己的问题复测重排能否带来足够的收益。重排需另装模型，表中用时包含检索和排序，不含网络传输、入库或后续核对原文。

~~~sh
python -m benchmarks.public_support --corpus full --queries all --cache-mb 1024 --compare-rerank models/reranker --rerank-budget compact --output work/tex-full-compact.json
~~~

### Full reranking budget · 常规重排

[0.24.0 checkout](https://github.com/lamp-agent/omnimind/tree/3357bc52f83c9c8b15f8aafb32ffa77d4964e873) · [Paired results](../benchmarks/results/tex/full-rerank.json)

This run uses the same local encoder, 68,184 posts, 2,906 questions and ONNX files as the compact experiment. Each query can send up to 24 segments and 384 tokens per pair to the cross-encoder. Both arms use one CPU thread for inference and the same 1,024 MiB vector cache. The control matches the five local hybrid quality measures above. Compare times within each run. The two budgets were measured with different releases and at different times.

| Search | Hit@1 | Hit@10 | Recall@10 | nDCG@10 | Median | P95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Local hybrid | 578 | 1,055 | 31.43% | 0.24943 | 367 ms | 639 ms |
| Hybrid + full | 664 | 1,120 | 33.30% | 0.27474 | 3,607 ms | 5,841 ms |

Reranking improved nDCG@10 for 397 questions, reduced it for 204 and tied for 2,305. The mean paired change was **0.02531**, with a 95% bootstrap interval of **[0.01918, 0.03167]**. There were 1,786 questions without a judged duplicate in the first ten results.

常规重排每题最多处理 24 个片段，每对最多 384 个词元。首位命中的题数从 578 变为 664，前十命中从 1,055 变为 1,120。相比本轮混合检索，有 397 题排名得分提高，204 题降低，2,305 题持平。两次实验的代码版本和运行时间不同。评估额外耗时应使用各自的对照组。两份报告没有逐题给出两种重排预算的直接差值。

~~~sh
python -m benchmarks.public_support --corpus full --queries all --cache-mb 1024 --compare-rerank models/reranker --output work/tex-full-rerank.json
~~~

## Choosing an encoder on the smaller panel · 小样本模型选择

| 2,048 posts, 128 questions | nDCG@10 | Recall@10 | Hit@1 | Hit@10 |
| --- | ---: | ---: | ---: | ---: |
| [Lexical](../benchmarks/results/tex/sample-local.json) | 0.51338 | 63.14% | 54 | 85 |
| [Local hybrid](../benchmarks/results/tex/sample-local.json) | 0.51851 | 64.18% | 52 | 86 |
| [Gemma dense](../benchmarks/results/tex/sample-gemma.json) | 0.67526 | 77.72% | 74 | 103 |
| [Gemma hybrid](../benchmarks/results/tex/sample-gemma.json) | 0.68697 | 80.46% | 75 | 106 |
| [Local hybrid + full reranker](../benchmarks/results/tex/sample-rerank.json) | 0.57075 | 66.00% | 66 | 89 |
| [Local hybrid + compact reranker](../benchmarks/results/tex/sample-compact.json) | 0.57413 | 64.96% | 68 | 87 |

Both 0.21.0 encoder runs used the same 3,894 segments, 171 judged pairs and a 256 MiB cache. The local hybrid gain over lexical is 0.00514 [−0.00598, 0.01509]. The interval includes zero. Gemma hybrid gains 0.17360 [0.11394, 0.23390] over lexical and wins 56 questions with 11 losses and 61 ties. On two CPU threads in FP32 its P95 was 415 ms.

The 0.24.0 [reranker](rerank.md) test alternates two hybrid searches per question on one index. A single ONNX CPU thread improves nDCG@10 by 0.05223 [0.02097, 0.08559] over local hybrid, with 26 wins, 16 losses and 86 ties. Its median search time rises from 37 ms to 4,759 ms. The 0.38.0 compact run gains 0.05562 [0.02265, 0.09046] over its own hybrid control with 27 wins, 15 losses and 86 ties. Its median increases from 26 ms to 1,064 ms. These separate runs compare each budget with its own baseline. They do not establish a quality advantage of one budget over the other.

Reproduce after placing the model files at the indicated paths. Set `OMP_NUM_THREADS=2` and `MKL_NUM_THREADS=2` for the Gemma run.

~~~sh
python -m benchmarks.public_support --encoder gemma --gemma-path models/embeddinggemma-2 --device cpu --dtype float32 --output work/tex-gemma.json
python -m benchmarks.public_support --compare-rerank models/reranker --output work/tex-rerank.json
python -m benchmarks.public_support --compare-rerank models/reranker --rerank-budget compact --output work/tex-compact.json
~~~

小样本保留了所选 128 题的全部标注正例，候选帖子缩减到 2,048 条。Gemma 混合检索的首位命中从关键词的 54 题升到 75 题。本地特征配合重排也有改善，单线程 CPU 的两次配对实验中，常规重排的中位耗时从 37 毫秒增至 4.76 秒，轻量重排从 26 毫秒增至 1.06 秒。两者分别与当次对照比较。对延迟敏感的应用可以先试 Gemma。选型时请在实际语料规模下复测，尤其不能用这组成绩替代全量结果。

## Search latency on 68,184 posts · 全量检索耗时

These comparisons keep the data, access grant, encoder and result limit fixed. They time a local `kb.search` call returning the top ten documents. They exclude HTTP, ingestion and the subsequent citation check. Each comparison alternates which plan runs first, after one warm-up per mode and plan. The runner fails if a single pair differs in result order, text, scores or citation metadata.

Each row below covers all 2,906 questions, with 29,060 identical hits between the two plans for that mode. Times are wall-clock milliseconds on a shared Core i9-13900KF, Ubuntu 24.04 under WSL, Python 3.12.3, SQLite 3.45.1, the local-v2 encoder and a 1,024 MiB vector cache. The intervals are paired 95% bootstrap intervals for the **mean** difference over questions (10,000 resamples). The reports also include CPU times. Compare within a row. The runs took place at different times under varying system load.

### Lexical candidate selection

[0.27.0 source](https://github.com/lamp-agent/omnimind/tree/bde356c62d14c7769bca6cf8480d0bb05a2f1a87) · [Full comparison](../benchmarks/results/tex/full-fts.json) · [128-question subset](../benchmarks/results/tex/128-fts.json)

| Mode | Join every match P50 / P95 | Rank postings first P50 / P95 | Mean change [95% interval] |
| --- | ---: | ---: | ---: |
| Lexical | 175 / 369 | 57 / 113 | −129 [−133, −126] |
| Hybrid | 446 / 735 | 325 / 509 | −128 [−133, −124] |

The second plan ranks full-text matches before reading catalog metadata. It checks the entire access predicate in SQL and uses the full join if the initial window may have missed authorized rows. The TeX panel searches a single readable collection. More selective grants may require the full join more often.

~~~sh
python -m benchmarks.public_support --corpus full --queries all --cache-mb 1024 --compare-fts --output work/public-support/fts.json
~~~

同一问题交替运行两种方案，逐条比对前十名的原文、顺序、分数和引用。先对全文索引中的匹配项打分，再按权限查询目录，关键词检索 P95 从 369 降到 113 毫秒，混合检索从 735 降到 509 毫秒。若筛选后可能漏掉可读记录，系统会改用完整查询。实验只查一个可读集合。权限范围很窄时，提速幅度可能不同。延迟按本地调用计时，未计入网络和单独回查原文的时间。

### Scoring queries without media features

[0.29.0 source](https://github.com/lamp-agent/omnimind/tree/40d61686c0bbf51a7e2187321e0bbdcc6f798fad) · [Full comparison](../benchmarks/results/tex/full-channels.json) · [128-question subset](../benchmarks/results/tex/128-channels.json)

The local encoder can give a text question visual or acoustic features, for example when it mentions a color or a pitch. On 2,844 of 2,906 queries all these coordinates were zero. The selected path computes only the text contribution for those queries. The other 62 take the original path. This does not change the on-disk vectors or apply to neural encoders.

| Mode | Full P50 / P95 | Selected P50 / P95 | Mean change [95% interval] |
| --- | ---: | ---: | ---: |
| Dense | 235 / 351 | 155 / 236 | −81 [−84, −79] |
| Hybrid | 297 / 463 | 217 / 340 | −82 [−86, −78] |

~~~sh
python -m benchmarks.public_support --corpus full --queries all --cache-mb 1024 --compare-channels --output work/public-support/channels.json
~~~

2,906 个问题中，有 2,844 个问题的视觉和声音特征全为零。仅针对这一部分跳过空通道，向量检索 P95 从 351 降到 236 毫秒，混合检索从 463 降到 340 毫秒。另 62 题仍走完整计算。此项只适用于内置的本地特征编码器，已有库无需重新入库。两次实验期间的机器负载不同，不能将各自的降幅直接相加。

### 工作台和 API 的前十个位置 · Desk and API results

同一问题在选定的 `tex` 集合内发出四次。API 默认按片段取 10 条，工作台普通搜索选择混合检索，取 20 条。两种数量再各测一次按文档分组。默认不分组时，同一篇帖子可能出现多次。这里保留它们占用的位置，只给第一次出现的相关帖子计分。第 11 条即使命中，也不能补到前 10 条。按文档取 10 条的排序摘要可与相同语料、题集和模型的标准混合检索对照。

~~~sh
python -m benchmarks.public_support --corpus full --queries sample --cache-mb 1024 --compare-views --output work/public-support/views-128.json
python -m benchmarks.public_support --corpus full --queries all --cache-mb 1024 --compare-views --output work/public-support/views-all.json
~~~

每个设置预热一次，每四题轮换执行顺序。使用独立的只读授权，计时从提交请求到解码响应，包含 FastAPI 路由、权限检查、检索和 JSON 处理，不含 TCP、浏览器渲染或随后重新打开首条引用的时间。比较前十个位置时还应看 `changed_top_10_posts`。请求 20 条时，候选范围可能变化，即使分组相同，前 10 条也未必一样。

The four requests use the same read-only grant for `tex` and the same hybrid encoder. They reproduce the API defaults (10 evidence slots) and regular desk search (20 slots), each with and without document grouping. A post earns credit once, at its first position in the original top ten. Repeated snippets occupy their slots. No later result moves up to fill a gap. Compare the grouped ten-post ranking hash with the standard hybrid run on the same panel. Use the grouped run for comparison with document retrieval benchmarks.

Each view gets one warm-up. A block of four questions balances request order. Timing covers the in-process ASGI request, authorization, routing, retrieval and JSON decoding. It excludes TCP, browser work and the separate read that verifies the first citation. The top ten can change with the requested limit because the candidate pool can change too. Check paired gains and losses, distinct posts per ten slots and response size alongside latency.

### Choosing one match per file · 何时按文件重搜

[Full run](../benchmarks/results/tex/views/views-2906.json) · [128 questions](../benchmarks/results/tex/views/views-128.json) · [Grouped control](../benchmarks/results/tex/views/control-128.json)

On 68,184 posts and 2,906 questions, the 0.62.0 HTTP comparison reopened the first citation successfully for all 11,624 requests. With a limit of 20, grouping by file gained a top-ten hit on 16 questions and lost one on 7. The first ten slots changed for 2,471 questions. P95 covers the in-process request described above.

| View · 检索方式 | Limit | Top 10 with repeated files · 有重复文件的题数 | Hit@10 count · 命中题数 | nDCG@10 | P95 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Segments · 片段 | 10 | 865 | 1,046 | 0.24808 | 202.93 |
| Segments · 片段 | 20 | 868 | 1,046 | 0.24792 | 208.29 |
| Files · 文件 | 10 | 0 | 1,055 | 0.24943 | 233.63 |
| Files · 文件 | 20 | 0 | 1,055 | 0.24943 | 235.75 |

工作台普通搜索默认返回最多 20 个片段。想看同一文件里的上下文，可以保留片段。想比较不同来源，出现重复文件时可点“按文件重搜”。服务会在原有范围内重新检索。上表统计前十个位置，界面提示统计本次返回的全部结果。

In two 0.55.0 runs, [local hybrid](../benchmarks/results/tex/paired/local-standard.json) gained 61 top-ten hits and lost 8 against lexical search. Adding the [compact reranker](../benchmarks/results/tex/paired/local-compact.json) to hybrid gained 31 and lost 17. Its larger benefit was at rank one, with 147 gains and 67 losses. P95 increased from 208 to 1,269 ms in that paired run. Both runs had identical ordered hybrid top tens. Timings reflect a shared machine.

同一批题中，本地混合检索比关键词检索在前十条内多命中 61 题、丢失 8 题。加上轻量重排后，相对混合检索多命中 31 题、丢失 17 题，首条净增 80 题。重排增加耗时，更适合优先看首条的场景。

### Immediately repeated searches · 重复提问

On the same 68,184 posts and 133,232 segments, [0.32.1](../benchmarks/results/tex/full-repeats.json) timed all 2,906 questions with the CPU `local-v2` encoder and 1,024 MiB of vector cache. The [128-question pilot](../benchmarks/results/tex/128-repeats.json) used the same corpus. The table uses the full run. Times are local search calls in milliseconds. The paired difference is the mean of per-question wall times with reuse minus those with a rescan, with a 95% bootstrap interval over 10,000 resamples.

| Search | Rescan P50 / P95 | Reuse P50 / P95 | Mean difference [95% interval] |
| --- | ---: | ---: | ---: |
| Lexical | 57.78 / 113.34 | 17.95 / 30.73 | −43.81 [−44.73, −42.92] |
| Dense | 177.28 / 274.12 | 18.73 / 32.06 | −166.02 [−167.74, −164.30] |
| Hybrid | 235.72 / 366.09 | 31.96 / 55.58 | −211.64 [−213.79, −209.54] |

Each question and mode gets one untimed search with a fresh single-entry [candidate cache](query-cache.md#reusing-candidate-scores) and a 300-second expiry. The two timed calls alternate order across questions. One rescans with reuse disabled. The other must hit exactly once. All three agree on the ordered passages and scores for every question, 29,060 returned passages per mode. Network requests, generation and the separate citation check are outside the timer. This measures a hit, without estimating how often real requests repeat. A different subject, grant, result limit or grouping can require another scan, even when clients share a library.

~~~sh
python -m benchmarks.public_support --corpus full --queries all --cache-mb 1024 --compare-repeats --output work/public-support/repeats.json
~~~

全量测试中，关键词、向量和混合检索各核对 29,060 条结果。每题、每种方式都先查一次，随后交替安排重新扫描和复用候选分数，两边都要重新读取有权查看的原文并排序。混合检索的 P95 从 366.09 降到 55.58 毫秒。这个结果只衡量同一身份、同一资料范围、资料未变、返回条数和分组相同、缓存命中的情况。不同入口即便共用一个库，默认返回条数也可能不同。该功能默认关闭，实际收益取决于问题重复率、更新频率和可用容量。
