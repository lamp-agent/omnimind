# Reordering the passage list in PDF retrieval

We tested the effect of enabling the [local text reranker](rerank.md) on the first list in [page fusion](vidore-fusion.md). It reorders the 24 leading hybrid passages, one per distinct page, before the combined vote. The whole-page BM25 list, visual and text embeddings, contribution per rank and document membership bonus stay fixed. The main comparison changes only this reranking step.

This is an evaluation of **supplied page images and Markdown**. It gives the text retriever and cross-encoder the supplied Markdown. It uses original images for the Gemma channel. The online service uses extracted text and previews, along with its configured encoder for passages. PDF extraction errors and a different passage model can change the outcome. No results were submitted to an official leaderboard.

## HR development measurements

All 318 English queries are included. The [full report](../benchmarks/results/vidore-reranked-hr.json) stores hashes, precision, average precision, recall and nDCG. The control lists use only the first 100 pages of each signal.

| Votes, in order | Document support | nDCG@10 | Precision@1 | Recall@10 |
| --- | --- | ---: | ---: | ---: |
| Reranked passage alone | Off | 0.549035 | 0.581761 | 0.576585 |
| Passage, BM25, image–text | Off | 0.578063 | 0.540881 | 0.632290 |
| Reranked passage, BM25, image–text | Off | 0.593556 | 0.569182 | 0.640323 |
| Passage, BM25, image–text | On | 0.587006 | 0.540881 | 0.644642 |
| Reranked passage, BM25, image–text | On | **0.605513** | 0.578616 | 0.651703 |
| Reranked passage, image–text | On | 0.610475 | 0.588050 | 0.672776 |
| Reranked passage, passage, BM25, image–text | On | 0.590812 | 0.553459 | 0.631963 |
| Reranked passage, BM25, image–text, reranked passage again | On | 0.601636 | 0.591195 | 0.636910 |

We tried all five vote combinations with and without the document bonus on HR. Removing the BM25 vote scored highest on this development set. The main comparison retains it so both sides use the three signals available in the default fusion pipeline. No attempt was made to optimize weights using Finance EN. The primary difference on HR was +0.01851 nDCG@10 with a descriptive 95% paired interval [+0.00606, +0.03079]. Of 318 questions, 122 improved, 77 regressed and 119 tied. The [grouping and resampling rule](vidore-fusion.md) is unchanged. The reranker adds CPU work on each question and has no effect on the visual encoder itself.

## Finance EN cross-domain test

We ranked 2,942 pages for each of 309 English questions. We checked every pre-reranking top 100 against the original hybrid passage list. The set of the first 24 entries and the order of entries 25–100 remained unchanged. The two original three-way rankings matched the independent [fusion run](vidore-fusion.md#transfer-to-finance-en) for every question. The [report](../benchmarks/results/vidore-reranked-finance-en.json) contains all eleven runs.

| Votes, in order | Document support | nDCG@10 | Precision@1 | Recall@10 |
| --- | --- | ---: | ---: | ---: |
| Reranked passage alone | Off | 0.529275 | 0.533981 | 0.589316 |
| Passage, BM25, image–text | Off | 0.608212 | 0.611650 | 0.657610 |
| Reranked passage, BM25, image–text | Off | 0.628640 | **0.653722** | 0.669061 |
| Passage, BM25, image–text | On | 0.624345 | 0.631068 | 0.679844 |
| Reranked passage, BM25, image–text | On | **0.641431** | 0.644013 | **0.689631** |
| Reranked passage, image–text | On | 0.634520 | 0.634304 | 0.688718 |
| Reranked passage, passage, BM25, image–text | On | 0.615766 | 0.614887 | 0.663827 |
| Reranked passage, BM25, image–text, reranked passage again | On | 0.624092 | 0.644013 | 0.666130 |

The predefined primary change gained 0.01709 nDCG@10, with a 95% paired interval of [+0.00650, +0.02767] over 299 groups. There were 112 wins, 66 losses and 131 ties. Dropping BM25, which had looked promising on HR, lost 0.00691 relative to the reranked three-list method here. Omitting document support gave better first-place precision but lower nDCG@10 and recall. The [published pipeline comparison](vidore.md#published-pipeline-comparisons) includes higher scores under other model and compute setups.

## 中文摘要

英文金融文档验证固定了在 HR 上选出的三路排名和同文档加分方式。只对段落候选中的前 24 页重新排序，nDCG@10 从 0.624345 提高到 0.641431。309 题中 112 题提升、66 题下降、131 题持平。移除整页关键词排名曾在 HR 上表现更好，在金融文档中却降至 0.634520。实验直接使用官方页面图和 Markdown。实际上传还会受到文字提取、OCR、渲染和索引配置的影响。

## Reproduction

Prepare the [lexical and cross-encoder rankings](vidore-lexical.md) using the pinned reranker and the [image and text matrices](vidore-gemma.md) for the same domain. Then run the commands below. Each rank run needs a new seal path. Scoring recomputes the orders and validates the seal before loading judgments. Use the same optional TREC installation as in the page fusion report.

~~~sh
python -m benchmarks.vidore_reranked rank work/vidore/hr work/rerank-hr.json --lexical work/vidore-runs/hr --gemma work/vidore/hr-gemma
python -m benchmarks.vidore_reranked score work/vidore/hr work/rerank-hr.json --lexical work/vidore-runs/hr --gemma work/vidore/hr-gemma --verify-trec
~~~

For Finance EN, replace the domain suffix in each path with `finance_en`. The rank stage checks the model and tokenizer hashes reported by the lexical runner and validates that only the first 24 pages can change order. The scorer cross-checks eleven rankings against TREC. Inputs, matrices and individual orders stay outside version control. Review the [data terms](vidore.md#attribution-and-data-handling) before preparing the inputs.
