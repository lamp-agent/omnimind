# CPU page retrieval from ViDoRe V3 Markdown

We tested six CPU retrieval methods on the English questions in HR and Finance EN. The runner reads the publisher's Markdown representation of each page. The results measure text retrieval. They do not measure OmniMind's own OCR, PDF layout analysis, figure interpretation or answer generation. See the [benchmark protocol, data terms and published comparisons](vidore.md).

## HR results

The [HR test set](https://huggingface.co/datasets/vidore/vidore_v3_hr/tree/0cdf0979f2c5a0fd3e335e6373b9da48a9fe3bc3) contains 1,110 pages from 14 documents. We ran all 318 English questions, including every question format. The primary comparison was stock hybrid retrieval against full-page BM25. We fixed the methods, query set and tie order before scoring. HR is a development domain for subsequent work. The [machine-readable report](../benchmarks/results/vidore-lexical-hr.json) includes all runs, ranking digests and the maximum per-query discrepancy from TREC.

| Method | nDCG@10 | Recall@10 | P@1 |
| --- | ---: | ---: | ---: |
| Whole-page BM25 | 0.484404 | 0.544546 | 0.452830 |
| Catalog lexical | 0.484033 | 0.535948 | 0.452830 |
| Catalog dense, local-v2 | 0.326860 | 0.365864 | 0.352201 |
| Catalog hybrid | 0.492491 | 0.540668 | 0.471698 |
| Hybrid + whole-page BM25, RRF | 0.504373 | 0.556573 | 0.477987 |
| Hybrid + mMARCO, CE | 0.549035 | 0.576585 | 0.581761 |

The hybrid score exceeded whole-page BM25 by 0.00809 in absolute nDCG@10. Its 95% paired bootstrap interval was [−0.01764, +0.03374], so the primary comparison is inconclusive. The fixed rank fusion gained 0.01997 [+0.00457, +0.03537] over the same baseline. Adding the cross-encoder to the stock hybrid retriever gave a gain of 0.06463 [+0.03581, +0.09339] over whole-page BM25. Its configuration was fixed before scoring, and its slower CPU pass finished after the first five runs.

Intervals are descriptive. Grouping identical positive page and relevance-grade sets gave 312 clusters. The scorer draws 5,000 paired bootstrap samples of clusters with replacement, keeps the query-weighted mean difference and reports the 2.5th and 97.5th percentiles. The seed is 20261213. Related questions may still span clusters, and intervals have no adjustment for multiple comparisons. These results cannot establish a ranking across the full benchmark.

## Finance EN cross-domain check

We applied the same six configurations to all **309 English questions** in the [Finance EN test set](https://huggingface.co/datasets/vidore/vidore_v3_finance_en/tree/7f432c176d82e27546501ad8064a713ac3071809). Six financial documents supplied 2,942 pages, 2,906 distinct page texts and 15,827 indexed chunks. None of the 1,461 positive question–page pairs involved the 19 blank pages. The [Finance EN report](../benchmarks/results/vidore-lexical-finance-en.json) includes ranking hashes, paired comparisons and per-method TREC checks.

| Method | nDCG@10 | Recall@10 | P@1 |
| --- | ---: | ---: | ---: |
| Whole-page BM25 | 0.528360 | 0.582326 | 0.530744 |
| Catalog lexical | 0.484623 | 0.549858 | 0.485437 |
| Catalog dense, local-v2 | 0.312909 | 0.355889 | 0.310680 |
| Catalog hybrid | 0.485608 | 0.542690 | 0.508091 |
| Hybrid + whole-page BM25, RRF | 0.531706 | 0.592990 | 0.550162 |
| Hybrid + mMARCO, CE | 0.529275 | 0.589316 | 0.533981 |

**Stock hybrid retrieval scored below whole-page BM25** by 0.04275 in nDCG@10. The paired difference was negative across the 95% bootstrap interval [−0.06821, −0.01764]. RRF had the highest point estimate among these six methods. Its difference from BM25 was +0.00335 [−0.01279, +0.01965]. The optional cross-encoder's difference was +0.00092 [−0.02733, +0.02945]. Both intervals include zero, so neither gain over BM25 is conclusive. The same descriptive bootstrap procedure used for HR yielded 299 Finance EN clusters.

We saved all six rankings before scoring. The separate cross-encoder pass used the same model and tokenizer as HR. On every question its input matched the original top 100 hybrid pages in order, and only positions 1–24 could change. Each method returned 100 distinct pages per question. The largest absolute discrepancy from TREC was below 3 × 10⁻¹⁶. These findings cover English retrieval from supplied Markdown on two domains. They cannot establish a multimodal leaderboard result.

### 中文解读

金融文档验证覆盖 6 份文档的 2,942 页和全部 309 个英文问题。**默认混合检索的 nDCG@10 为 0.485608，低于整页 BM25 的 0.528360**，差值为 −0.04275，配对自助法的 95% 区间为 [−0.06821, −0.01764]。固定排名融合（RRF）和可选交叉编码器重排（CE）的得分略高于整页 BM25，但两者相对 BM25 的差值区间都包含零，尚不能据此确认稳定提升。

六路候选均在评分前封存，CE 只重排原混合检索的前 24 页。此处使用数据集提供的页面 Markdown，只衡量英文页面检索。实验没有评估原始页面图像、系统自身的 OCR 与版面分析、图表理解或答案生成，也无法据此判断全模态系统的整体排名。

## What the runner indexes

- The [data loader](../benchmarks/vidore_data.py) checks every shard. Ranking requests only the page identifier, Markdown, question identifier, language and question text. The keys connect results to rows. Document names, page numbers, images, reference answers and judgments never enter retrieval. Text already present in the supplied Markdown, including any captions or running headers, remains available.
- Each page becomes a separate Markdown document through `KnowledgeBase.ingest`. An opaque SHA-256 of the page identifier with the fixed prefix `page-rank-v1\0` supplies both the source key and insertion order. The catalog uses a constant middle dot as the title. The adapter strips leading byte-order marks and replaces unsupported control characters with spaces. Searches use a read-only principal scoped to one collection.
- HR produced 4,830 chunks from 1,110 pages with 1,090 distinct page texts. Identical pages retain separate keys. Empty or whitespace-only pages receive a middle-dot placeholder in the catalog and contribute zero tokens to whole-page BM25. They remain in the candidate corpus and metric denominators. The runner filters their IDs from returned rankings. None of the 1,731 positive English judgments target the 12 empty pages.
- `whole` treats each page as one row. It uses the [baseline tokenizer](../benchmarks/baseline.py), unique query terms, Okapi BM25 with k1 = 1.2 and b = 0.75, and insertion order for ties. This in-memory control lives in the benchmark.
- `lexical`, `dense` and `hybrid` call the normal catalog `search` API with `group_by="document"` and limit 100. The catalog keeps the best matching chunk for each page. Each hit's source, title, tags and text offsets are checked against the input. Default local-v2 uses feature hashing. Dense search is exact.
- `rrf` adds reciprocal rank scores 1 / (60 + rank) over the top 100 whole-page and hybrid results, with one-based ranks, zero for absent pages and insertion order for ties. This fusion is an experiment outside the serving API.
- The optional `ce` run uses the [pinned mMARCO cross-encoder](rerank.md). Stock hybrid search reranks the leading 24 distinct pages using one representative chunk per page. The model runs on CPU with two inference threads. Weight and tokenizer hashes are checked before indexing.

## Reproduce from the repository root

Use a new run directory for each attempt. For the six-row comparison, first [prepare the pinned model](rerank.md#install-a-pinned-model) at `models/rerank`. Run the commands below. The optional `--verify-trec` check needs `pytrec-eval-terrier` on a supported Python platform. To run only the first five methods, omit `--reranker models/rerank`.

```sh
python -m pip install -e ".[rerank]" "pyarrow>=20" pytrec-eval-terrier
python -m benchmarks.vidore_data work/vidore/hr --parts corpus queries --download
python -m benchmarks.vidore_lexical rank work/vidore/hr work/vidore-runs/hr --reranker models/rerank
python -m benchmarks.vidore_data work/vidore/hr --parts qrels --download
python -m benchmarks.vidore_lexical score work/vidore/hr work/vidore-runs/hr --verify-trec --output work/vidore-runs/hr/report.json
```

Ranking needs no judgments. It writes a manifest and ordered ID lists under the run directory and removes its temporary catalog. Scoring checks the split, ranking hashes and complete question coverage. The metric uses TREC linear gain and logarithmic discount. The reference environment used Windows x86-64, Python 3.12.10, SQLite 3.49.1, NumPy 2.5.5, PyArrow 26.0.1, ONNX Runtime 1.32.0, tokenizers 0.23.3 and pytrec-eval-terrier 0.5.11. Floating-point kernels may change near ties across platforms.

For Finance EN, replace the `hr` directory component of every input, run and report path above with `finance_en`. Its corpus spans three Parquet shards. Keep all downloaded content, catalogs, model files and individual rankings under ignored local directories.
