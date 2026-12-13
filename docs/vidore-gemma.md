# ViDoRe v3 page retrieval with EmbeddingGemma 2

How much of a document page can a retriever find from pixels alone? This controlled study compares four representations of the same 1,110 pages on all 318 English questions in the [pinned ViDoRe v3 HR test split](https://huggingface.co/datasets/vidore/vidore_v3_hr/tree/0cdf0979f2c5a0fd3e335e6373b9da48a9fe3bc3).

## HR English results

| Mode | nDCG@10 | Precision@1 | Recall@10 |
| --- | ---: | ---: | ---: |
| Image | 0.46461 | 0.44340 | 0.53835 |
| Markdown | 0.53343 | 0.53145 | 0.58457 |
| Equal | 0.53368 | 0.51887 | 0.59356 |
| Joint | 0.52695 | 0.51887 | 0.58287 |

Equal fusion and Markdown alone differed by 0.00025 nDCG@10. That gap provides little evidence for choosing fusion. Text alone placed a relevant page first on 169 questions, compared with 165 for each combined method and 141 for image alone. Equal fusion retrieved a slightly larger share of relevant pages within the first ten.

OmniMind 0.4.0 produced the frozen BF16 vectors on an RTX 4090. Replaying the same 3,624 encoder inputs through the benchmark produced identical top-ten ranking digests for all four modes. As a separate local check, the dense catalog ranked the stored vectors for image, Markdown and joint retrieval. Its top ten matched the matrix ranking in order for all 954 searches. This check exercised scoring and ordering with precomputed vectors. Equal fusion is a separate benchmark calculation.

## What was measured

| Mode | Page representation | Scoring |
| --- | --- | --- |
| Image | Original image bytes, decoded to RGB | One image cosine |
| Markdown | Supplied page Markdown | One text cosine |
| Equal | Image and Markdown encoded separately | Arithmetic mean of both cosines over the entire corpus |
| Joint | Image and Markdown in one Segment | One joint cosine |

Every call uses one segment through OmniMind's `KnowledgeBase.encode` and Gemma backend. Text questions use the search-query prompt. Documents use the document prompt and the encoder's 2,048-token text cap. The loader passes no extra file names, titles, page numbers or answer fields to the model. The 12 pages without usable Markdown remain candidates for image, equal and joint retrieval. For these pages the text-only run skips the page, the equal run halves its image cosine, and the joint run uses its image vector. All 318 questions stay in the denominator.

The primary metric is nDCG@10, macro-averaged over questions with the independent [ViDoRe scorer](../benchmarks/vidore_score.py). Grades use linear gain. Grades 1 and 2 both count for binary precision and recall. Ranking uses unrounded float32 cosines and ascending numeric page ID for exact ties. Equal fusion retains negative scores before averaging. All ten selected results must clear the engine's dense score threshold. The matrix computation follows the same dot product as the engine's dense scorer.

The benchmark measures page representations. The normal PDF import path can render a 1,280-pixel preview, compress it as JPEG and split the embedded text into 1,800-character chunks. Here 858 pages have more than 1,800 Markdown characters, yet each yields a single representation per mode. The three runs with text have access to dataset-supplied Markdown. These results do not measure PDF extraction, OCR accuracy, hybrid search, answer generation or generalization across domains. Pretraining overlap is unknown.

## Reproduce the run

Run from a checkout. Review the dataset terms and obtain a local [EmbeddingGemma 2 snapshot](https://huggingface.co/google/embeddinggemma-2) under its upstream terms. The runner loads local weights only. The following shell example uses a CUDA device with BF16 support.

~~~sh
python -m pip install -e ".[gemma]" "pyarrow>=20"
export OMNIMIND_GEMMA_PATH=/path/to/embeddinggemma-2
export OMNIMIND_GEMMA_DEVICE=cuda
export OMNIMIND_GEMMA_DTYPE=bfloat16
python -m benchmarks.vidore_data work/vidore/hr --parts corpus queries --download
python -m benchmarks.vidore_gemma encode work/vidore/hr work/vidore/hr-gemma
python -m benchmarks.vidore_data work/vidore/hr --parts qrels --download
python -m benchmarks.vidore_gemma score work/vidore/hr work/vidore/hr-gemma --output work/vidore/hr-gemma/aggregate.json
~~~

Only the explicit download commands fetch data. For an offline run, pre-stage the pinned files and omit those commands. Encoding uses the shared [verified loader](../benchmarks/vidore_data.py), streams the images in small batches and reads only inputs. Before any scoring, it saves all four ranking digests and the full score matrix checksum. Scoring verifies these digests before opening relevance judgments. Use a separate run directory for each model or dataset. Numerical differences between accelerator libraries may change ranks near ties.

The private `scores.npz` file has query rows and page columns, indexed by `query_id` and `corpus_id`. The four arrays are `image`, `markdown`, `equal` and `joint`. The `has_text` mask identifies available Markdown. Each file in `rankings/` is a top-ten run compatible with the [independent scorer](vidore.md). Keep the cache local. The public [aggregate report](../benchmarks/results/vidore-gemma-hr.json) contains run provenance, ranking digests and metrics without raw pages, questions, judgments or vectors.

## 中文说明

本次对照固定了 HR 测试集的全部 1,110 页和 318 道英文题，分别评估原图、数据集提供的 Markdown、两个余弦分数的等权平均，以及一次前向完成的图文联合编码。四组排名先封存再评分。只有原图组不依赖现成文字，另外三组均使用数据集提供的 Markdown。公开结果只衡量单页检索，不能据此判断真实 PDF 解析和 OCR 质量，也不能推断对完整 ViDoRe v3 的排名。

等权融合和纯 Markdown 的 nDCG@10 分别为 0.53368 和 0.53343，差距只有 0.00025。纯 Markdown 在 318 题中有 169 题首条命中，等权融合有 165 题。若更重视前十条覆盖的相关页面，等权融合的 Recall@10 略高，达到 0.59356。这个结果不足以证明融合在其他领域也能带来改进。
