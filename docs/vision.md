# Flickr8k cross-modal retrieval

This test asks whether a caption can find its photograph and whether a photograph can find any of its five descriptions. It uses [the Flickr8k authors' ranking task](https://hockenmaier.cs.illinois.edu/Framing_Image_Description/KCCA.html) and the [pinned jxie/flickr8k test split](https://huggingface.co/datasets/jxie/flickr8k/tree/56f58c967835f7c508d684f36bd7897cca9d7634/data). The repository distributes the evaluator and aggregate scores only. Original images and captions remain subject to their upstream terms. Review these before downloading.

## Reproduce from the repository root

Install OmniMind as described in the main README. PyArrow is only needed for reading this benchmark. Downloading the test set is explicit and requires approximately 137 MB. The private cache defaults to `work/vision`, outside version control. Use `--root` to relocate it.

```sh
python -m pip install "pyarrow>=20"
python -m benchmarks.vision --download --encoder local --output work/vision/local.json
```

The first command below reruns a smaller deterministic sample. For the second, install the Gemma extra and configure `OMNIMIND_GEMMA_PATH` with a local EmbeddingGemma 2 snapshot. Its default device is CPU. Use `--direction text-to-image` or `--direction image-to-text` to evaluate just one direction. Omit `--images 100` to run the entire test split.

```sh
python -m benchmarks.vision --images 100 --encoder local --output work/vision/local-100.json
python -m benchmarks.vision --images 100 --encoder gemma --output work/vision/gemma-100.json
```

For offline evaluation, put the verified artifact at `<root>/flickr8k-test.parquet` and omit `--download`. Temporary galleries and individual files are removed at the end. JSON contains provenance, encoder identification, aggregate hit counts, rates, coverage counts and elapsed times. A corpus mismatch fails before parsing.

### Optional batch execution

The default path exercises the catalog. For faster evaluation of the model, append `--batched`. This route bypasses SQLite writes and reads. It still runs OmniMind's image reader, encoder and dense block scorer. The following commands score the full split.

```sh
python -m benchmarks.vision --batched --encoder local --output work/vision/local-batched.json
python -m benchmarks.vision --batched --encoder gemma --output work/vision/gemma-batched.json
```

All three encoders use the same inputs for query and gallery photos, so a batch run embeds each JPEG once. Text is encoded twice. Gemma uses separate document and query prompts. The scorer uses the same opaque gallery ordering, 1,024-row blocks, 60-candidate pool, positive-score threshold and tie ordering as the dense engine. In particular, it rounds published scores to seven decimal places before the final stable sort. Neural batch size can change floating-point scores. Report the execution path and test population with each result.

### Verify the catalog against batch scoring

```sh
python -m benchmarks.vision --replay-dense --encoder local --output work/vision/local-verified.json
python -m benchmarks.vision --replay-dense --encoder gemma --output work/vision/gemma-verified.json
```

`--replay-dense` enables batching and adds a second pass through the public catalog. The model computes vectors once. An in-memory adapter keys the vectors by hashes of the actual preprocessed bytes and by role. It keeps repeated descriptions in their original encoding order. The adapter receives no gallery identity or relevance label.

The benchmark then creates a fresh database for each direction, calls `KnowledgeBase.ingest` on the raw files and `KnowledgeBase.search` on every query, and feeds the adapter's vectors to the normal indexer and retriever. It compares each ordered top-ten list, including short or empty results, then checks all aggregate metrics. A pass requires the same input hashes, the expected number of lookups and identical result lists. The replay verifies stored retrieval using the same batch vectors. A separate non-batched run tests independent model calls. On a list mismatch, the run fails and saves a diagnostic file in the local benchmark cache with aggregate scores and anonymous query ordinals.

### Compare a research baseline

The [OpenAI CLIP ViT-B/32 model card](https://huggingface.co/openai/clip-vit-base-patch32) describes its intended research use. The evaluator uses a [standalone adapter](../benchmarks/clip_baseline.py) with the CLIP processor's 224-pixel RGB input and a 77-token limit. It supplies the original English caption with no added prompt. This option requires `--batched` or `--replay-dense`. It is available only to the benchmark.

Install the `gemma` extra for its Torch, TorchVision and Transformers dependencies. Point `OMNIMIND_CLIP_PATH` at a local copy of the [pinned snapshot](https://huggingface.co/openai/clip-vit-base-patch32/tree/3d74acf9a28c67741b2f4f2ea7635f0aaf6f0268). Verify [pytorch_model.bin](https://huggingface.co/openai/clip-vit-base-patch32/blob/3d74acf9a28c67741b2f4f2ea7635f0aaf6f0268/pytorch_model.bin) against SHA-256 `a63082132ba4f97a80bea76823f544493bffa8082296d62d71581a4feff1576f`.

The adapter checks all eight required file digests before loading the model. To fetch the snapshot explicitly with the Hugging Face CLI in PowerShell, run

```powershell
hf download openai/clip-vit-base-patch32 --revision 3d74acf9a28c67741b2f4f2ea7635f0aaf6f0268 --exclude '*.h5' '*.msgpack' --local-dir work/models/clip-vit-base-patch32
$env:OMNIMIND_CLIP_PATH = "work/models/clip-vit-base-patch32"
```

With `OMNIMIND_GEMMA_PATH` and `OMNIMIND_CLIP_PATH` set, these PowerShell commands reproduce the GPU configurations. To run on CPU, omit the device variables and use `float32` for both models.

```powershell
$env:OMNIMIND_GEMMA_DEVICE = "cuda"
$env:OMNIMIND_GEMMA_DTYPE = "bfloat16"
$env:OMNIMIND_GEMMA_BATCH_SIZE = "4"
python -m benchmarks.vision --replay-dense --encoder gemma --output work/vision/gemma-batch-1000.json
$env:OMNIMIND_CLIP_DEVICE = "cuda"
$env:OMNIMIND_CLIP_DTYPE = "float32"
$env:OMNIMIND_CLIP_BATCH_SIZE = "4"
python -m benchmarks.vision --replay-dense --encoder clip --output work/vision/clip-batch-1000.json
```

## Protocol

### Input verification

The evaluator pins release `56f58c967835f7c508d684f36bd7897cca9d7634`, file `data/test-00000-of-00001-42a2661d12c73e48.parquet`, 136,773,352 bytes. SHA-256 `f3bc4c3548ec1d9bb3c445c871cfcd3aca6003e3d4786e404fc9356b5215410d`.

We verified 1,000 distinct test JPEGs and five caption slots per image. All 1,000 test filenames also matched the [intro/flickr8k test partition](https://huggingface.co/datasets/intro/flickr8k/tree/c7a02cb487da0eca729e133194b0f842cb578c08/test) in a separate check. This checks test membership only. The script verifies the artifact bytes separately.

### Gallery construction

In the catalog path, each direction starts from an empty index. The benchmark invokes `KnowledgeBase.ingest` and `KnowledgeBase.search` with exact dense retrieval and a limit of 10. It disables enrichment, approximate search and lexical fusion. It uses the v1 gallery order defined by `_key` in [the evaluator](../benchmarks/vision.py), constant titles and independent opaque source keys for photographs and captions. Only the scoring process sees pair assignments. The gallery for image retrieval contains no caption text.

All 5,000 original English caption slots query 1,000 photographs. Conversely, each photograph queries 5,000 caption slots. These slots contain 4,993 distinct strings after trimming surrounding whitespace. Repeated caption strings stay separate. Only the five original slots for the same photograph count as positives. The evaluator does not infer additional positives from semantic similarity.

### Scoring

R@K is the proportion of queries with at least one assigned positive in the first K results. MRR@10 averages reciprocal rank of the first assigned positive, with zero assigned to misses. Empty rankings stay in the denominator. The uniform reference computes the probability of at least one success in K samples without replacement among all gallery entries. It assumes a full ranking, whereas the engine can return fewer than K items.

For `--images 100`, sort the zero-based test row numbers by the SHA-256 digest of `flickr8k-retrieval-v1:select:<row>` and take the first 100, retaining all five captions each. This reduces both the query set and the gallery. Its results must not be compared directly with the 1,000-photo task.

## Measured scores

The runs used OmniMind 0.1.0, NumPy 2.5.5, Pillow 13.0.0, SciPy 1.18.1 and PyArrow 26.0.1. The handcrafted encoder ran on CPU with Python 3.12.10 and `local-v2`. R@K values below are percentages. The MRR column is a unitless fraction. Only counts, scores and provenance appear in the [aggregate JSON files](../benchmarks/results/vision/). Local CPU scores matched between the catalog and batch paths for both gallery sizes. A second run of the 100-photo CPU test reproduced every count and ranking metric in both directions. A full replay matched all 6,000 ordered results for the local encoder.

| Full test split | Nonempty / queries | R@1 | R@5 | R@10 | MRR@10 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Gemma, batch + replay, text → image | 5,000 / 5,000 | 81.76% | 95.92% | 98.20% | 0.878380 |
| Gemma, batch + replay, image → text | 1,000 / 1,000 | 89.90% | 98.10% | 99.80% | 0.935550 |
| CLIP ViT-B/32, batch + replay, text → image | 5,000 / 5,000 | 55.24% | 81.64% | 89.42% | 0.665118 |
| CLIP ViT-B/32, batch + replay, image → text | 1,000 / 1,000 | 71.40% | 92.00% | 95.70% | 0.799626 |
| Local text → image | 1,807 / 5,000 | 0.06% | 0.52% | 0.84% | 0.002306 |
| Local image → text | 1,000 / 1,000 | 0.00% | 1.30% | 2.10% | 0.005301 |
| Uniform reference, text → image | 5,000 / 5,000 | 0.10% | 0.50% | 1.00% | — |
| Uniform reference, image → text | 1,000 / 1,000 | 0.10% | 0.50% | 1.00% | — |

| Fixed 100-photo smoke test | Nonempty / queries | R@1 | R@5 | R@10 | MRR@10 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Local text → image | 166 / 500 | 0.80% | 4.80% | 8.00% | 0.025693 |
| Local image → text | 100 / 100 | 3.00% | 7.00% | 12.00% | 0.050623 |
| Gemma, individual calls, text → image | 500 / 500 | 94.80% | 99.80% | 100.00% | 0.970567 |
| Gemma, individual calls, image → text | 100 / 100 | 96.00% | 100.00% | 100.00% | 0.977500 |
| Gemma, batch + replay, text → image | 500 / 500 | 94.80% | 99.60% | 100.00% | 0.970500 |
| Gemma, batch + replay, image → text | 100 / 100 | 96.00% | 100.00% | 100.00% | 0.977500 |

We evaluated both gallery sizes with [EmbeddingGemma 2](https://huggingface.co/google/embeddinggemma-2/tree/f9972ac22e696a105c482202646979e33e4b5a1e) using 768 dimensions. Reproduction settings were Python 3.13.12, Torch 2.12.1+cu130, TorchVision 0.27.1+cu130, Transformers 5.27.1, `OMNIMIND_GEMMA_DEVICE=cuda` and `OMNIMIND_GEMMA_DTYPE=bfloat16`. The engine reported `gemma2:768:v1:bfloat16:2a23fb7c122e76b4d88de935`.

On the [full split](../benchmarks/results/vision/gemma-batched-1000.json), Gemma retrieved the assigned photo first for 4,088 of 5,000 descriptions. It found one of the five assigned captions first for 899 of 1,000 photos. All 6,000 ordered top-ten lists matched the catalog replay.

The [CLIP ViT-B/32 comparison](../benchmarks/results/vision/clip-batched-1000.json) used 512 dimensions, CUDA, float32 and batches of four photos or 16 captions. It returned 2,762 correct first-place photographs and 714 correct first-place captions. All 6,000 ordered top-ten lists matched its catalog replay. Both models ran on the same test split with the same candidate galleries, relevance labels, library versions and scoring. Gemma's R@1 was higher by 26.52 percentage points for text → image and 18.50 points for image → text. The models use different image transforms, text instructions, vector dimensions and numeric precision. These scores compare the tested configurations and do not isolate any single design choice.

Gemma batch verification used `OMNIMIND_GEMMA_BATCH_SIZE=4` and the same model snapshot. The [independent catalog run](../benchmarks/results/vision/gemma-engine-100.json) returned 499 top-five hits across 500 text queries. The [batch run](../benchmarks/results/vision/gemma-batched-100.json) returned 498. Both returned 474 first-place hits. The small difference illustrates that numerical precision and padding can affect rank order. All 600 ordered lists from batch scoring matched the catalog replay of those same vectors.

### Interpretation

The handcrafted encoder performs close to chance on this open-vocabulary task. Among 5,000 caption queries, 3,193 produced no results. Its limited visual vocabulary cannot represent much of the object and event detail in these descriptions. Synthetic tests of color, shape or signal matching should therefore be interpreted narrowly. On the same fixed 100-photo subset, switching to EmbeddingGemma 2 increased first-place hits from 4 to 474 among 500 caption queries, and from 3 to 96 among 100 image queries. Both comparisons use identical galleries, query counts and pairing labels. The smaller task is considerably easier than the full test split.

Both neural models may have seen test material during pretraining. We cannot verify overlap. The catalog and batch measurements use OmniMind's JPEG preprocessing, retrieval cutoffs and tie handling. The standard catalog and verified replay paths exercise storage and lookup. The data mirror, transformation choices, caption duplicates, query instructions and result filtering may differ from a research implementation. This evaluation uses one split and reports no leaderboard placement. It does not measure audio, video, question answering, permissions, Chinese language retrieval or training-data overlap.

## 中文说明

固定的 Flickr8k 测试集包含 1,000 张照片和 5,000 条英文描述。默认路径调用真实知识库的入库和检索接口，分别建立纯图、纯文索引，计算前 K 条内至少一次命中的比例与前十名首个命中的平均倒数排名。未返回结果也计入分母。轻量离线编码器的命中率接近随机水平，说明颜色和形状匹配无法替代开放词汇的图文语义检索。

在完整测试集上，EmbeddingGemma 2 以文搜图首条命中 4,088/5,000（81.76%），以图搜文首条命中 899/1,000（89.90%）。将同一批向量经过知识库的入库和检索流程重放，6,000 条查询的前十名排序均与内存计算一致。同一测试集上的 CLIP ViT-B/32 研究基线也通过了全部 6,000 条查询的重放检查，两个方向的首位命中率分别为 55.24% 与 71.40%。Gemma 分别高 26.52 与 18.50 个百分点。两个模型使用各自的图像处理、文本提示、维度和数值精度，预训练数据与测试集是否重叠仍未核实。这些结果只说明两套配置在此英文图文任务上的差异。

在固定 100 张图的子集上，EmbeddingGemma 2 以文搜图首条命中 474/500，以图搜文首条命中 96/100。这个任务缩小了候选库，分数只能和相同子集比较。批处理路径复用相同的图片预处理、向量模型和密集检索打分函数，跳过数据库读写。额外使用 `--replay-dense` 可将批量向量送入真实知识库，验证每条查询的完整前十条排序。运行报告不包含原始图片、描述或逐条检索结果。
