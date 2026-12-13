# ViDoRe V3 page retrieval

This evaluation measures whether a system retrieves the pages supporting a question. Each page can contain prose, tables, figures and other visual elements. The score covers retrieval only. Answer generation, citation correctness and visual localization need separate tests.

## Test populations

| Domain | Documents | Indexed pages | English questions | All six languages | Judgments |
| --- | ---: | ---: | ---: | ---: | ---: |
| [HR](https://huggingface.co/datasets/vidore/vidore_v3_hr/tree/0cdf0979f2c5a0fd3e335e6373b9da48a9fe3bc3) | 14 | 1,110 | 318 | 1,908 | 10,386 |
| [Finance EN](https://huggingface.co/datasets/vidore/vidore_v3_finance_en/tree/7f432c176d82e27546501ad8064a713ac3071809) | 6 | 2,942 | 309 | 1,854 | 8,766 |

Both repositories provide a `test` split. Neither supplies a separate training or validation split. The [official pipeline submission protocol](https://github.com/illuin-tech/vidore-benchmark/tree/de1d88c14c31d9e0d761b7099fe6eb4f876f8912#how-to-submit-your-results) evaluates all English questions. Every query format is included. The other translations are French, German, Italian, Portuguese and Spanish. These corpora have no Chinese test questions. Translations share information and should not be used as independent development examples for the same questions.

We used HR for method development and Finance EN for cross-domain evaluation. See [three-way fusion](vidore-fusion.md#transfer-to-finance-en) and [page reranking](vidore-reranked.md#finance-en-cross-domain-test) for the completed runs. Freeze the retrieval code, model revision, preprocessing, candidate count, tie order and fusion weights before checking Finance results. Keep every attempted ranking locally. Any changes informed by a domain's results must be reported as development on that domain. The two domains cannot establish a benchmark-wide ranking.

Our development results cover [passage and full-page text retrieval](vidore-lexical.md), [single-page embeddings](vidore-gemma.md) and [rank fusion](vidore-fusion.md). The document-aware method additionally uses page membership in the source file. Its input differs from a page-only submission.

## Reproduce from a checkout

The data loader pins repository revisions, file sizes, row counts and SHA-256 hashes. The full Parquet files total about 443 MB for HR and 1.27 GB for Finance EN. Use a directory ending in `hr` or `finance_en`. The following commands download the input tables explicitly. Omit `--download` to validate files that are already present.

```sh
python -m pip install "pyarrow>=20"
python -m benchmarks.vidore_data work/vidore/hr --parts corpus queries --download
python -m benchmarks.vidore_data work/vidore/finance_en --parts corpus queries --download
```

Use [the lexical retrieval runner](vidore-lexical.md) or supply another retrieval system. The loader yields two lists of dictionaries. A retrieval system can use the supplied Markdown, original page images or both. State which inputs and models it used. Results using supplied Markdown measure retrieval from that representation and do not test the system's own OCR or PDF extraction.

```python
from benchmarks.vidore_data import load_inputs, verified_paths

folder = "work/vidore/hr"
pages, queries = load_inputs(folder)
# Pages have corpus_id and markdown. Queries have query_id, query and language.
image_shards = verified_paths(folder, "corpus")
```

To read images, stream the `corpus_id` and `image` columns in small batches with `pyarrow.parquet.ParquetFile.iter_batches`. Retain the original page ID when mapping results back. A page ID is an opaque key. Do not infer relevance from it or use document names, reference answers, query metadata other than language selection, bounding boxes or relevance labels as ranking inputs. The original queries file contains additional answer fields, so read only the projected columns. Distribute only the projections to a separate retrieval process if access isolation is needed.

Save one UTF-8 JSON object per run mapping every selected query ID to distinct page IDs in rank order. The scorer also accepts a map of page IDs to finite numeric scores. Tied scores use descending string page IDs, following TREC. An explicit list preserves its own tie order. A minimal example of the file format uses fictitious IDs.

```json
{"123": ["7", "15", "2"], "456": []}
```

Freeze the runs before retrieving the relevance judgments. For the English rankings saved as `run.json` in each directory, run

```sh
python -m benchmarks.vidore_data work/vidore/hr --parts qrels --download
python -m benchmarks.vidore_score work/vidore/hr/run.json --data-dir work/vidore/hr
python -m benchmarks.vidore_data work/vidore/finance_en --parts qrels --download
python -m benchmarks.vidore_score work/vidore/finance_en/run.json --data-dir work/vidore/finance_en
```

The CLI reports aggregate metrics, coverage, dataset revision and ranking-file SHA-256. Missing query IDs fail by default. Empty rankings count as zero. For an upstream-compatible incomplete run, use `--allow-missing` to include missing queries as zeros. Duplicate or unknown IDs fail validation. To evaluate another language, supply just that language's results and use, for example, `--language french`. To score all translations together with a per-language breakdown, supply the whole set and use `--language all`.

## Scoring and verification

Primary metric **nDCG@10** uses linear graded gain. At one-based rank *r* the gain is the official relevance score divided by log₂(*r* + 1). Sum the first ten gains and divide by the best attainable sum at ten for that query. Unjudged pages have zero gain. The final score is the arithmetic mean over questions. Precision, recall and truncated average precision treat positive grades as relevant. Precision divides by the requested cutoff, even for short lists. Recall and truncated average precision divide by the total number of relevant pages.

The [upstream loader](https://github.com/illuin-tech/vidore-benchmark/blob/de1d88c14c31d9e0d761b7099fe6eb4f876f8912/src/vidore_benchmark/pipeline_evaluation/dataset_loader.py) and [evaluator](https://github.com/illuin-tech/vidore-benchmark/blob/de1d88c14c31d9e0d761b7099fe6eb4f876f8912/src/vidore_benchmark/pipeline_evaluation/evaluator.py) define the target behavior. For an optional independent check of the local formulas against `pytrec_eval`, run

```sh
python -m pip install "pytrec-eval-terrier==0.5.11"
python -m benchmarks.vidore_score work/vidore/hr/run.json --verify-trec
```

This assigns descending ordinal scores to the supplied top ten and compares each query and metric. A discrepancy above 1e−12 fails the run. A separate check exercised the upstream evaluator on 1,908 HR queries with random rankings, ties, empty lists and omitted rows. The largest absolute difference across ten metrics was below 1e−15. This verifies metric agreement only. An official submission also requires the upstream runner and timing information.

## Published pipeline comparisons

The [upstream results snapshot](https://github.com/illuin-tech/vidore-benchmark/tree/de1d88c14c31d9e0d761b7099fe6eb4f876f8912/results/metrics) includes 13 pipelines for both domains. The table shows selected reported English `aggregated_metrics.by_language.english.ndcg_cut_10` values on a 0–1 scale. Each linked directory contains the corresponding `vidore_v3_hr.json` and `vidore_v3_finance_en.json` reports. These are external measurements. Compute budgets, input modalities, reranking and model availability vary.

| Pipeline | HR | Finance EN |
| --- | ---: | ---: |
| [mxbai-edge-colbert-v0-32m](https://github.com/illuin-tech/vidore-benchmark/tree/de1d88c14c31d9e0d761b7099fe6eb4f876f8912/results/metrics/mxbai-edge-colbert-v0-32m) | 0.526068 | 0.481184 |
| [Qwen3-Embedding-8B](https://github.com/illuin-tech/vidore-benchmark/tree/de1d88c14c31d9e0d761b7099fe6eb4f876f8912/results/metrics/qwen3_embedding_8B) | 0.523266 | 0.547767 |
| [Nemotron Embed VL 1B v2, image and text](https://github.com/illuin-tech/vidore-benchmark/tree/de1d88c14c31d9e0d761b7099fe6eb4f876f8912/results/metrics/nvidia_llama-nemotron-embed-vl-1b-v2_mod_image_text) | 0.608042 | 0.647519 |
| [Nemotron Embed and Rerank VL 1B v2, image and text](https://github.com/illuin-tech/vidore-benchmark/tree/de1d88c14c31d9e0d761b7099fe6eb4f876f8912/results/metrics/nvidia_llama-nemotron-embed-rerank-vl-1b-v2_mod_image_text) | 0.657347 | 0.718018 |
| [Nemotron ColEmbed VL 8B v2](https://github.com/illuin-tech/vidore-benchmark/tree/de1d88c14c31d9e0d761b7099fe6eb4f876f8912/results/metrics/nvidia_nemotron-colembed-vl-8b-v2) | 0.684051 | 0.699433 |
| [VisAgentRet with EVIE 4.5B and GLM-5.3 Flash](https://github.com/illuin-tech/vidore-benchmark/tree/de1d88c14c31d9e0d761b7099fe6eb4f876f8912/results/metrics/visagentret_evie-4.5b_glm-5.3-flash) | 0.745131 | 0.766693 |

The [three-signal method with document membership and passage reranking](vidore-reranked.md) scored 0.6055 on HR and 0.6414 on Finance EN. HR informed method selection. Finance EN used that fixed recipe. These local measurements omit the upstream timing protocol and are not official submissions.

## Attribution and data handling

António Loison and colleagues describe the benchmark in [ViDoRe V3, ACL 2026](https://aclanthology.org/2026.acl-long.755/). The [HR data card](https://huggingface.co/datasets/vidore/vidore_v3_hr/blob/0cdf0979f2c5a0fd3e335e6373b9da48a9fe3bc3/README.md) and [Finance EN data card](https://huggingface.co/datasets/vidore/vidore_v3_finance_en/blob/7f432c176d82e27546501ad8064a713ac3071809/README.md) place annotations, judgments and associated metadata under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The documents and parsed text retain their publishers' terms. Check the `license` field in each dataset's `documents_metadata` before reuse. This repository publishes evaluation code and aggregate metrics. Keep downloaded files, images, text projections, individual rankings, indexes and model artifacts outside version control.
