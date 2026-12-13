# A fixed test of two encoders for Chinese photo search

This protocol is fixed before measuring either local E5 or the ensemble. The previous Gemma run and the [published comparison](xm3600-zh.md) are known. The question is whether averaging two complete rankings' underlying scores justifies operating both encoders on this task.

Use the same pinned Chinese XM3600 test rows and checksums, with all 7,174 queries and 3,600 original RGB images. Reuse the sealed 768-dimensional Gemma vectors. Use [E5-Omni-7B](https://huggingface.co/Haon-Chen/e5-omni-7B/tree/e7679b8ddcc20bf351811bedbca38e9cfee334d6) in BF16 with its sentence-transformers prompt, the original Chinese caption after `Query: `, one image placeholder for each image document, dynamic resolution and the final attended token (3,584 dimensions). Normalize each representation separately. Do not use any label, language translation, text extracted from photos, cross-encoder or gallery feedback for ranking.

[Compute](../benchmarks/photo_fusion.py) signed float32 cosine scores over the entire gallery for each encoder. Average them with equal weights before taking the top ten, breaking ties by descending document ID. Seal all three rankings before calculating effectiveness. Cross-check nDCG@10 and Recall@1/5/10 with TREC. Report the full comparison even if the ensemble loses.

The primary metric is query-mean nDCG@10. Resample photos with all their captions together, using 5,000 paired bootstrap draws and seed 20261213. For each of the two ensemble comparisons, require a point gain of at least 0.005 and a positive lower limit of the two-sided 97.5% percentile interval (Bonferroni, family alpha 0.05) to recommend the additional encoder for quality. The E5 versus Gemma comparison is exploratory, with a 95% interval. Recall is descriptive. No weight search or second attempt on these test labels will count as a confirmatory result.

External scores provide context only. This experiment cannot establish a global ranking across languages, audio, video, mixed-source answers or deployed search. Training overlap with the public test data is unknown.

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
~~~

The [comparison driver](../benchmarks/xm3600_fusion.py) checks the original Gemma order against its seal. It reads the E5 image and caption batches in groups of four and 32, respectively. Streaming can process several consecutive checkpoints through one decoder pass. No query exceeds the 512-byte fast path. Each checkpoint holds at most 32 images or 128 queries. To stop after the next completed block, create an empty file called `pause` in the challenger directory. Remove it and repeat the encode command to resume. Failed digest, version or mode checks require a clean directory. Keep line endings consistent when moving files.

The [catalog replay](../benchmarks/xm3600_e5_catalog.py) uses a fresh temporary database, one file per original, neutral titles, RGB inputs, exact search, a 128 MiB vector cache and hybrid ranking. It disables OCR, the audio expert and enrichment. It checks decoded pixels, preview digests and the exact query text before reusing model outputs. The public encoder still normalizes the vectors. Each query goes through the normal catalog search. This measures the effects of ingestion, storage and retrieval with known embeddings. It excludes live model latency and differences between online single-item and offline batched inference. The catalog can resolve ties differently from TREC.

Keep only aggregate results in public files. Model weights, intermediate representations, source media, text, per-query predictions and databases belong outside the release.

## External comparison set

The [reference file](../benchmarks/results/xm3600-zh-references.json) covers all 53 files named `XM3600T2IRetrieval.json` in [this frozen MTEB results commit](https://github.com/embeddings-benchmark/results/commit/b9df48520a98155dbc202d704c858a44e55c542d). Twelve entries have the required data revision and Chinese test split. The other 41 use different revisions. The highest same-revision result is [E5-Omni-7B](https://github.com/embeddings-benchmark/results/blob/b9df48520a98155dbc202d704c858a44e55c542d/results/Haon-Chen__e5-omni-7B/ffea4ae1382fc26dc9fc337a89ced3fab58e408b/XM3600T2IRetrieval.json) at 0.86535 nDCG@10. MTEB versions vary. One entry discloses calibration on this benchmark. The scope excludes papers, services and model releases without matching files at that commit.

With a local Git clone of [embeddings-benchmark/results](https://github.com/embeddings-benchmark/results), run the [offline reference check](../benchmarks/xm3600_references.py). It requires the commit, trees and the 53 task blobs. It verifies the file manifest and each blob ID before reading the scores.

~~~sh
python -m benchmarks.xm3600_references --repo ../results --output work/e5/references.json
~~~
