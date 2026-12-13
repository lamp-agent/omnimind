# ViDoRe v3 page retrieval with EmbeddingGemma 2

Does adding page images to Markdown improve retrieval? We compared four representations on every English question in two ViDoRe v3 test splits. We first ran HR, then froze the same four methods for a separate Finance EN evaluation.

## HR English results

The [pinned HR split](https://huggingface.co/datasets/vidore/vidore_v3_hr/tree/0cdf0979f2c5a0fd3e335e6373b9da48a9fe3bc3) has 1,110 pages and 318 English questions. The [HR report](../benchmarks/results/vidore-gemma-hr.json) includes all four runs.

| Mode | nDCG@10 | Precision@1 | Recall@10 |
| --- | ---: | ---: | ---: |
| Image | 0.46461 | 0.44340 | 0.53835 |
| Markdown | 0.53343 | 0.53145 | 0.58457 |
| Equal | 0.53368 | 0.51887 | 0.59356 |
| Joint | 0.52695 | 0.51887 | 0.58287 |

Equal fusion and Markdown alone differed by 0.00025 nDCG@10. That gap provides little evidence for choosing fusion. Text alone placed a relevant page first on 169 questions, compared with 165 for each combined method and 141 for image alone. Equal fusion retrieved a slightly larger share of relevant pages within the first ten.

OmniMind 0.4.0 produced the frozen BF16 vectors on an RTX 4090. Replaying the same 3,624 encoder inputs through the benchmark produced identical top-ten ranking digests for all four modes. As a separate local check, the dense catalog ranked the stored vectors for image, Markdown and joint retrieval. Its top ten matched the matrix ranking in order for all 954 searches. This check exercised scoring and ordering with precomputed vectors. Equal fusion is a separate benchmark calculation.

## Finance EN results

The [pinned Finance EN split](https://huggingface.co/datasets/vidore/vidore_v3_finance_en/tree/7f432c176d82e27546501ad8064a713ac3071809) has 2,942 pages and 309 English questions. We designated equal fusion as the primary method before scoring and retained all four runs in the [Finance EN report](../benchmarks/results/vidore-gemma-finance-en.json).

| Mode | nDCG@10 | Precision@1 | Recall@10 |
| --- | ---: | ---: | ---: |
| Image | 0.47817 | 0.47573 | 0.53238 |
| Markdown | 0.55424 | 0.54369 | 0.62043 |
| Equal | 0.56335 | 0.55663 | 0.62026 |
| Joint | 0.56478 | 0.55340 | 0.63436 |

Equal fusion improved nDCG@10 by 0.00911 over Markdown and placed a relevant page first on 172 questions, up from 168. Joint encoding led on nDCG@10 and Recall@10. Its nDCG@10 advantage over equal fusion was 0.00143, and it placed a relevant page first on 171 questions. The ordering of the two combined methods changed between domains.

OmniMind 0.5.0 used the same EmbeddingGemma 2 snapshot, encoder code and BF16 precision as the HR run. The NVIDIA GeForce RTX 4090 processed one segment at a time. PyTorch reported a peak of 1,721 MiB allocated and 2,478 MiB reserved on the GPU. These figures cover the PyTorch allocator. The run resumed twice from verified vector checkpoints when host memory ran low.

We reconstructed all 1,236 Finance EN top-ten lists from the frozen score matrices and verified their ranking digests. An independent check with `pytrec-eval-terrier==0.5.11` reproduced all 40 aggregate metrics. The maximum absolute difference across 12,360 per-question metric values was 2.22 × 10⁻¹⁶.

## What was measured

| Mode | Page representation | Scoring |
| --- | --- | --- |
| Image | Original image bytes, decoded to RGB | One image cosine |
| Markdown | Supplied page Markdown | One text cosine |
| Equal | Image and Markdown encoded separately | Arithmetic mean of both cosines over the entire corpus |
| Joint | Image and Markdown in one Segment | One joint cosine |

Every call uses one segment through OmniMind's `KnowledgeBase.encode` and Gemma backend. Text questions use the search-query prompt. Documents use the document prompt and the encoder's 2,048-token text cap. The loader passes no extra file names, titles, page numbers or answer fields to the model.

Twelve HR pages and 19 Finance EN pages have no usable Markdown. The text-only run skips these pages, the equal run halves their image cosine, and the joint run uses their image vector. Image retrieval includes every page. Each domain's averages include every English question.

The primary metric is nDCG@10, macro-averaged over questions with the independent [ViDoRe scorer](../benchmarks/vidore_score.py). Grades use linear gain. Grades 1 and 2 both count for binary precision and recall. Ranking uses unrounded float32 cosines and ascending numeric page ID for exact ties. Equal fusion retains negative scores before averaging. All ten selected results must clear the engine's dense score threshold. The matrix computation follows the same dot product as the engine's dense scorer.

The benchmark measures page representations. The normal PDF import path can render a 1,280-pixel preview, compress it as JPEG and split the embedded text into 1,800-character chunks. Here 858 HR pages and 2,604 Finance EN pages exceed 1,800 Markdown characters. Each still contributes just one text input per mode that uses text. The three runs with text have access to dataset-supplied Markdown. The scores do not measure PDF extraction, OCR accuracy, hybrid search or answer generation. Two domains cannot establish performance across the full benchmark. Pretraining overlap is unknown.

## Reproduce the run

Run from a checkout. Review the dataset terms and obtain a local [EmbeddingGemma 2 snapshot](https://huggingface.co/google/embeddinggemma-2) under its upstream terms. The runner loads local weights only. The following shell example uses a CUDA device with BF16 support.

~~~sh
python -m pip install -e ".[gemma]" "pyarrow>=20"
export OMNIMIND_GEMMA_PATH=/path/to/embeddinggemma-2
export OMNIMIND_GEMMA_DEVICE=cuda
export OMNIMIND_GEMMA_DTYPE=bfloat16
for domain in hr finance_en
do
  data="work/vidore/$domain"
  run="work/vidore/$domain-gemma"
  python -m benchmarks.vidore_data "$data" --parts corpus queries --download
  python -m benchmarks.vidore_gemma encode "$data" "$run"
  python -m benchmarks.vidore_data "$data" --parts qrels --download
  python -m benchmarks.vidore_gemma score "$data" "$run" --output "$run/aggregate.json"
done
~~~

Only the explicit download commands fetch data. For an offline run, pre-stage the pinned files and omit those commands. Encoding uses the shared [verified loader](../benchmarks/vidore_data.py), streams the images in small batches and reads only inputs. Before any scoring, it saves all four ranking digests and the full score matrix checksum. Scoring verifies these digests before opening relevance judgments. Use a separate run directory for each model or dataset. Numerical differences between accelerator libraries may change ranks near ties.

The private `scores.npz` file has query rows and page columns, indexed by `query_id` and `corpus_id`. The four arrays are `image`, `markdown`, `equal` and `joint`. The `has_text` mask identifies available Markdown. Each file in `rankings/` is a top-ten run compatible with the [independent scorer](vidore.md). Keep the cache local. Public reports contain run provenance, ranking digests and metrics without raw pages, questions, judgments or vectors.

To repeat the optional Finance EN cross-check on the saved rankings, run

~~~sh
python -m pip install "pytrec-eval-terrier==0.5.11"
for mode in image markdown equal joint
do
  python -m benchmarks.vidore_score "work/vidore/finance_en-gemma/rankings/$mode.json" \
    --data-dir work/vidore/finance_en --verify-trec
done
~~~

## 中文说明

两次对照均评估原图、数据集提供的 Markdown、两个余弦分数的等权平均，以及一次前向完成的图文联合编码。四组排名先封存再评分。只有原图组不依赖现成文字。公开结果只衡量单页检索，不能据此判断真实 PDF 解析和 OCR 质量，也不能推断在完整 ViDoRe v3 上的排名。

### HR 英文检索

[HR 报告](../benchmarks/results/vidore-gemma-hr.json)覆盖 1,110 页和全部 318 道英文题。等权融合和纯 Markdown 的 nDCG@10 分别为 0.53368 和 0.53343，差距只有 0.00025。纯 Markdown 有 169 题首条命中，等权融合有 165 题。若更重视前十条覆盖的相关页面，等权融合的 Recall@10 略高，达到 0.59356。

### Finance EN 跨领域复核

[Finance EN 报告](../benchmarks/results/vidore-gemma-finance-en.json)覆盖 2,942 页和全部 309 道英文题。评分前已固定等权融合作为主要方法，并保留原图、纯 Markdown 和图文联合编码作为对照。

| 页面表示 | nDCG@10 | 首条命中率 | Recall@10 |
| --- | ---: | ---: | ---: |
| 原图 | 0.47817 | 0.47573 | 0.53238 |
| 纯 Markdown | 0.55424 | 0.54369 | 0.62043 |
| 等权融合 | 0.56335 | 0.55663 | 0.62026 |
| 图文联合编码 | 0.56478 | 0.55340 | 0.63436 |

等权融合比纯 Markdown 的 nDCG@10 高 0.00911，首条命中从 168 题增至 172 题。图文联合编码首条命中 171 题，nDCG@10 和 Recall@10 在这次对照中最高。联合编码的 nDCG@10 仅比等权融合高 0.00143，两种方法在 HR 上的先后顺序相反。现有结果还不足以判断哪一种适合所有领域。

Finance EN 使用 OmniMind 0.5.0，沿用 HR 的模型快照和编码代码，在一张 RTX 4090 上以 BF16 逐条编码。PyTorch 记录的显存分配峰值为 1,721 MiB，预留峰值为 2,478 MiB。我们从冻结的相似度矩阵重建并核对了 1,236 组前十排名，使用 `pytrec_eval` 独立复核的 40 项汇总值全部一致。
