# A fixed test of two encoders for Chinese photo search

For the published measurement use [v0.11.0](https://github.com/lamp-agent/omnimind/tree/v0.11.0). New runs also record the resident E5 layer count. Keep a separate output directory for each configuration. Source checksums prevent mixing encoder revisions.

This protocol is fixed before measuring either local E5 or the ensemble. The previous Gemma run and the [published comparison](xm3600-zh.md) are known. The question is whether averaging two complete rankings' underlying scores justifies operating both encoders on this task.

Use the same pinned Chinese XM3600 test rows and checksums, with all 7,174 queries and 3,600 original RGB images. Reuse the sealed 768-dimensional Gemma vectors. Use [E5-Omni-7B](https://huggingface.co/Haon-Chen/e5-omni-7B/tree/e7679b8ddcc20bf351811bedbca38e9cfee334d6) in BF16 with its sentence-transformers prompt, the original Chinese caption after `Query: `, one image placeholder for each image document, dynamic resolution and the final attended token (3,584 dimensions). Normalize each representation separately. Do not use any label, language translation, text extracted from photos, cross-encoder or gallery feedback for ranking.

[Compute](../benchmarks/photo_fusion.py) signed float32 cosine scores over the entire gallery for each encoder. Average them with equal weights before taking the top ten, breaking ties by descending document ID. Seal all three rankings before calculating effectiveness. Cross-check nDCG@10 and Recall@1/5/10 with TREC. Report the full comparison even if the ensemble loses.

The primary metric is query-mean nDCG@10. Resample photos with all their captions together, using 5,000 paired bootstrap draws and seed 20261213. For each of the two ensemble comparisons, require a point gain of at least 0.005 and a positive lower limit of the two-sided 97.5% percentile interval (Bonferroni, family alpha 0.05) to recommend the additional encoder for quality. The E5 versus Gemma comparison is exploratory, with a 95% interval. Recall is descriptive. No weight search or second attempt on these test labels will count as a confirmatory result.

External scores provide context only. This experiment cannot establish a global ranking across languages, audio, video, mixed-source answers or deployed search. Training overlap with the public test data is unknown.

## Results on the locked protocol

[Local aggregate report](../benchmarks/results/xm3600-zh-fusion.json) · [Pre-scoring decision rule](https://github.com/lamp-agent/omnimind/blob/d1aefc6a0592a3670f4d794b3841830f1a947a8c/docs/photo-fusion.md) · [Run this profile](e5.md#e5-with-embeddinggemma-2)

| Local system | nDCG@10 | Recall@1 | Recall@5 | Recall@10 | First-place hits |
| --- | ---: | ---: | ---: | ---: | ---: |
| Gemma | 0.81326 | 0.69222 | 0.88528 | 0.93170 | 4,966 |
| E5 | 0.86530 | 0.76540 | 0.93003 | 0.95846 | 5,491 |
| Equal fusion | **0.88217** | **0.78882** | **0.93895** | **0.96892** | **5,659** |

Fusion gained 0.01688 nDCG@10 over local E5 with a 97.5% paired interval of [0.01307, 0.02061]. It gained 0.06892 over Gemma with an interval of [0.06332, 0.07456]. Both meet the [fixed rule](https://github.com/lamp-agent/omnimind/commit/d1aefc6a0592a3670f4d794b3841830f1a947a8c). Relative to E5 the mean gain per photo improved for 709 photos, declined for 371 and stayed equal for 2,520. At the query level there were 168 more first-place hits and 75 more top-ten hits. Even with two models, 223 descriptions missed the top ten.

The local fusion score is 0.01682 above the highest of the 12 same-revision entries in our [public comparison set](../benchmarks/results/xm3600-zh-references.json). This is an aggregate comparison with external reports. The paired intervals refer only to the local runs. No submission to the MTEB leaderboard was made. Two encoders have higher inference and storage costs than a single model. This result cannot identify the best knowledge base across modalities.

The local E5 run uses the [native snapshot](https://huggingface.co/Haon-Chen/e5-omni-7B/tree/e7679b8ddcc20bf351811bedbca38e9cfee334d6). Its four safetensors hashes match [the revision cited by MTEB](https://huggingface.co/Haon-Chen/e5-omni-7B/tree/ffea4ae1382fc26dc9fc337a89ced3fab58e408b). The prompt and pooling follow the [upstream wrapper](https://github.com/embeddings-benchmark/mteb/blob/2.12.32/mteb/models/model_implementations/e5_omni_models.py) and the model's sentence-transformers template. Local E5 trails its published score by about 0.00005. No change was made to the weights or query instructions to close this gap.

The E5 encoding stage with [streaming](e5.md#resource-trade-off), Gemma vector checks and ranking took 881 seconds on one RTX 4090. Peak PyTorch tensor allocation was 4.78 GiB. This excludes the previous Gemma encoding pass, downloads, scoring and catalog ingestion. An independent implementation reproduced all three ordered top-ten hashes, counts and intervals. The maximum absolute difference across numerical results was below 4 × 10⁻¹⁶. The 544 images also encoded during a pilot had bit-identical vectors after a clean restart with stricter source and environment checks. No pilot vector was reused.

## What the catalog returns

[Single E5 replay](../benchmarks/results/xm3600-zh-e5-catalog.json) · [Dual replay](../benchmarks/results/xm3600-zh-dual-catalog.json)

End-to-end catalog ranking with recorded model outputs matched the dual raw run on all 7,174 ordered top tens. The SHA-256 digest of the complete ordered predictions agreed. Each of the two input streams and the combined representation covered 3,600 original images and 7,174 captions. The search scored all 25,826,400 query–photo pairs. On the [standalone E5 code](https://github.com/lamp-agent/omnimind/tree/f5dd68f7acd4b26a8c2e105af901a376e10d47c4), one top ten changed, without changing the gain for any question. Both catalog replays used RGB and hybrid search. The previous [JPEG and RGB comparison](xm3600-catalog.md) concerns Gemma alone.

The [dual replay](../benchmarks/xm3600_dual_catalog.py) substitutes input-verified recorded vectors at **each** model boundary. It runs the product's real vector combination, normalization, ingestion, storage, filtering and scoring. It does not make 7,174 live inference requests. Live batching can change low-order bits, and per-query response time is a separate measurement.

## 中文结论

[等权双模型](e5.md#e5-with-embeddinggemma-2)在 7,174 条中文描述中有 5,659 条首位命中，6,951 条在前十名内命中。与单用 E5 相比，首位净增 168 条，nDCG@10 从 0.86530 提高到 0.88217。对两组比较做校正后，提升的置信区间下限都大于零。对 371 张照片，按照片统计的平均得分反而下降。

在新建的 RGB 资料库中，逐项核对原图像素和查询文本后复用两个模型的向量。完成 25,826,400 对图文打分，7,174 条查询的前十名和顺序全部与原图直检一致。这次回放不包含逐条实时推理的延迟。

同一数据版本的 12 条公开结果中最高为 0.86535。公开记录采用的模型和运行环境不同，统计区间只针对本地成对实验。两种模型联合运行需要更多计算和存储，测试范围限于中文描述查照片，不代表全模态问答、企业权限或生产时延的表现。

## Reproduce the comparison

Start with a clean checkout. Retain the source tree, the original Parquet file, all blocks and the ranking seal from [the Gemma run](xm3600-zh.md#reproduction). Follow the [E5 setup guide](e5.md) for the second snapshot. The comparison uses the same MTEB task definition, document IDs, human descriptions and gallery order throughout. Read the [dataset terms](xm3600-zh.md#attribution-and-publication) before fetching the data.

~~~sh
python -m pip install -e '.[e5]' pyarrow==26.0.1 pytrec-eval-terrier==0.5.11
export OMNIMIND_E5_PATH="$PWD/models/e5-omni-7B"
export OMNIMIND_E5_DEVICE=cuda:0
export OMNIMIND_E5_STREAM=1
python -m benchmarks.xm3600_fusion --root work/xm3600-zh --challenger work/e5/measured encode
python -m benchmarks.xm3600_fusion --root work/xm3600-zh --challenger work/e5/measured score --output work/e5/full-results.json
python -m benchmarks.xm3600_e5_catalog rank --root work/xm3600-zh --challenger work/e5/measured --out work/e5/catalog
python -m benchmarks.xm3600_e5_catalog score --root work/xm3600-zh --challenger work/e5/measured --out work/e5/catalog --output work/e5/catalog-results.json
python -m benchmarks.xm3600_dual_catalog rank --root work/xm3600-zh --challenger work/e5/measured --out work/e5/dual-catalog
python -m benchmarks.xm3600_dual_catalog score --root work/xm3600-zh --challenger work/e5/measured --out work/e5/dual-catalog --output work/e5/dual-catalog-results.json
~~~

To reproduce the historical single E5 catalog source hashes, run the two `xm3600_e5_catalog` commands in a checkout of [f5dd68f7](https://github.com/lamp-agent/omnimind/tree/f5dd68f7acd4b26a8c2e105af901a376e10d47c4) with the same line endings. The dual release adds a route in `embeddings.py`. Use a separate output directory when switching versions.

The [comparison driver](../benchmarks/xm3600_fusion.py) checks the original Gemma order against its seal. It reads the E5 image and caption batches in groups of four and 32, respectively. Streaming can process several consecutive checkpoints through one decoder pass. No query exceeds the 512-byte fast path. Each checkpoint holds at most 32 images or 128 queries. To stop after the next completed block, create an empty file called `pause` in the challenger directory. Remove it and repeat the encode command to resume. Failed digest, version or mode checks require a clean directory. Keep line endings consistent when moving files.

The [catalog replay](../benchmarks/xm3600_e5_catalog.py) uses a fresh temporary database, one file per original, neutral titles, RGB inputs, exact search, a 128 MiB vector cache and hybrid ranking. It disables OCR, the audio expert and enrichment. It checks decoded pixels, preview digests and the exact query text before reusing model outputs. The public encoder still normalizes the vectors. Each query goes through the normal catalog search. This measures the effects of ingestion, storage and retrieval with known embeddings. It excludes live model latency and differences between online single-item and offline batched inference. The catalog can resolve ties differently from TREC.

Keep only aggregate results in public files. Model weights, intermediate representations, source media, text, per-query predictions and databases belong outside the release.

## External comparison set

The [reference file](../benchmarks/results/xm3600-zh-references.json) covers all 53 files named `XM3600T2IRetrieval.json` in [this frozen MTEB results commit](https://github.com/embeddings-benchmark/results/commit/b9df48520a98155dbc202d704c858a44e55c542d). Twelve entries have the required data revision and Chinese test split. The other 41 use different revisions. The highest same-revision result is [E5-Omni-7B](https://github.com/embeddings-benchmark/results/blob/b9df48520a98155dbc202d704c858a44e55c542d/results/Haon-Chen__e5-omni-7B/ffea4ae1382fc26dc9fc337a89ced3fab58e408b/XM3600T2IRetrieval.json) at 0.86535 nDCG@10. MTEB versions vary. One entry discloses calibration on this benchmark. The scope excludes papers, services and model releases without matching files at that commit.

With a local Git clone of [embeddings-benchmark/results](https://github.com/embeddings-benchmark/results), run the [offline reference check](../benchmarks/xm3600_references.py). It requires the commit, trees and the 53 task blobs. It verifies the file manifest and each blob ID before reading the scores.

~~~sh
python -m benchmarks.xm3600_references --repo ../results --output work/e5/references.json
~~~
