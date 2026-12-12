# FSD50K uploader descriptions

## Frozen evaluation and overlap check

The primary experiment keeps all 256 selected descriptions and all 256 recordings from the FSD50K evaluation split. The test concerns text-to-audio retrieval. The experiment indexes 534 time windows in a dedicated local knowledge base. Every query has one designated target recording.

The following sensitivity analysis was registered after checking the handcrafted CPU pipeline and **before inspecting results from any of the three neural retrieval configurations**. The proposal arose from a source-ID audit, independent of model performance. It does not change the primary experiment.

- Compare the Freesound ID of every selected clip with all numeric `sound_id` values from the [Clotho v2.1 metadata](https://zenodo.org/records/4783391) for development, validation and evaluation. Compare the same IDs with the numeric `src_file` values in the [ESC-50 metadata](https://github.com/karolpiczak/ESC-50/blob/master/meta/esc50.csv).
- Remove a query if its paired recording has any matching ID. Keep the complete original gallery, full rankings, parser, search mode and relevance rules unchanged. No replacement queries are drawn. The 12 matched queries include 5 from Clotho development, 0 from Clotho validation, 2 from Clotho evaluation and 5 from ESC-50. The four matched sets are disjoint. The sensitivity set has 244 queries and 256 candidates. Recompute the same metrics and paired bootstrap on the retained queries.
- Treat the five Clotho development matches as possible training overlap and the two evaluation matches as possible model-selection exposure. ESC-50 is a separate evaluation set already used by this project. Its five overlaps test dependence on earlier evaluation material. These matches establish a shared source recording, even when the time intervals, target sound and written descriptions differ.
- The 19 unavailable Clotho source IDs (8 development, 6 validation, 5 evaluation) are unknown. The audit makes no decision for missing identifiers, unexamined datasets, mirrored recordings under different IDs or model training records that have not been disclosed. The 244-query result cannot certify a contamination-free test.

## Data, attribution and scope

[Eduardo Fonseca, Xavier Favory, Jordi Pons, Frederic Font and Xavier Serra](https://arxiv.org/abs/2010.00475) released [FSD50K](https://zenodo.org/records/4060432), a sound event dataset curated from Freesound. Its collection-level license is [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Individual recordings have separate licenses. This evaluation selects only recordings explicitly marked [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) in the official metadata. Credit also belongs to the original Freesound uploaders for their descriptions and recordings. Their source identifiers, attribution and license fields remain in the local evaluation metadata.

This is an independent retrieval experiment on a derived subset of the official evaluation split. FSD50K's principal task is sound event classification. A free-form uploader description may mention the recording process, location or context outside the audible signal. Different effects can sound alike. Each query has only one credited positive, even if another recording sounds equally appropriate. We did not transcribe the audio, generate captions or use class labels to create queries.

### Verification

The downloader uses the [Fhrozen/FSD50k mirror](https://huggingface.co/datasets/Fhrozen/FSD50k) at revision `ccf1acaff12f3f4a4c10052dddafbb6d22152c9b`. This avoids downloading over six gigabytes of split ZIP archives. The data needed for this experiment totals 242,291,452 bytes.

We independently compared the mirror with the [original Zenodo release](https://zenodo.org/records/4060432). The evaluation metadata is byte-for-byte identical to the member in `FSD50K.metadata.zip` (archive MD5 `b9ea0c829a411c1d42adb9da539ed237`). All 256 WAV byte counts and CRC32 checksums matched the official central directory in `FSD50K.eval_audio.zip`. The latter comparison checks against the archive directory without independently redownloading each member. The sample contained 256 distinct PCM digests, 2,695.34 seconds of 44.1 kHz mono 16-bit audio. The shortest recording lasts approximately 0.33 seconds and the longest 29.81 seconds.

Every evaluation verifies pinned SHA-256 digests before opening a catalog. The [benchmark implementation](../benchmarks/audio_captions.py) hashes the metadata file, the newline-separated selected IDs in selection order and the concatenation of the 256 binary WAV digests in that same order. The resulting protocol fingerprint is `fe7f866223f70d0b4014455ed69c4bc2d4a463c5d2106449966c599576976f65`.

### Selection before scoring

1. Load all 10,231 rows of `eval_clips_info_FSD50K.json`. Count normalized descriptions across the entire split. The normalizer extracts lowercase Latin letter runs after Unicode case folding.
2. Keep CC0 rows with an uploader, a unique normalized description of 8–24 words and at least two distinct words from a fixed list of common English words. The text filter excludes selected URL, markup and long-number patterns, and accepts ASCII plus a small set of typographic quotes and dashes. This approximates English without requiring an external language model.
3. Sort eligible rows by the SHA-256 digest of `fsd50k-eval-cc0-descriptions-v1:select:<Freesound ID>`. Choose the first 256 with distinct trimmed, case-folded uploader names. Use the original description with surrounding whitespace removed. No manual screening or replacement follows.
4. Use opaque filenames and a constant title. Only the scoring code maps the description to its target WAV. The KB never receives uploader information, Freesound IDs, titles, labels or descriptions while indexing the audio.

### Retrieval and scoring

Each configuration uses the production `KnowledgeBase.ingest` and `KnowledgeBase.search` APIs with `mode="dense"`, exact vector lookup, raw audio and no lexical ranking, transcription, translation or external generation. A single collection contains the sound files. The default analyzer produced between one and six time windows per recording. The evaluator requests up to 100 evidence hits, keeps the first occurrence of each recording in order, then scores the first ten distinct recordings. Empty lists count as misses. The engine can filter nonpositive scores and uses its own candidate pools.

The three `OMNIMIND_AUDIO_MODE` settings use the same search API. In `off` only the primary encoder scores candidates. In `clap` the CLAP side index scores audio. In `hybrid` the two audio scores are combined by the product. The recorded configuration scored every eligible audible window with both models before truncation, using 30% Gemma and 70% CLAP. This setting is independent of lexical fusion. Reusing a catalog verifies its marker, source digests, titles, encoder identity, document population and total segment count. When needed the side index is filled before the first query.

R@1, R@5 and R@10 are first-positive hit rates across all queries. A uniformly random complete ranking would average 0.39%, 1.95% and 3.91%, respectively. MRR@10 is the mean reciprocal rank of the positive, assigning zero to misses. Paired bootstrap comparisons resample aligned queries with replacement 10,000 times, using seed 42. Intervals span the empirical 2.5th and 97.5th percentiles. They describe uncertainty within this fixed gallery. Related sounds can still create dependence despite the one-uploader rule.

## Reproduction

Install the project and optional model dependencies from the repository root. Place the prepared Gemma and CLAP snapshots in local model directories and set `OMNIMIND_GEMMA_PATH` and `OMNIMIND_CLAP_PATH`. Leave `OMNIMIND_TRANSLATION_PATH` unset. Network access for benchmark inputs is opt-in. The first command can run without either model.

```sh
python -m benchmarks.audio_captions --download --prepare-only
python -m benchmarks.audio_captions --encoder local --audio-mode off --trace --output work/audio-captions/local.json
python -m benchmarks.audio_captions --download --audit-trace work/audio-captions/local.json --output work/audio-captions/local-audit.json
```

For the GPU evaluation we used an NVIDIA RTX 4090, Python 3.13.12, Torch 2.12.1+cu130 and Transformers 5.27.1. [EmbeddingGemma 2](https://huggingface.co/google/embeddinggemma-2/tree/f9972ac22e696a105c482202646979e33e4b5a1e) used 768-dimensional embeddings and bfloat16. [LAION CLAP HTSAT unfused](https://huggingface.co/laion/clap-htsat-unfused/tree/8fa0f1c6d0433df6e97c127f64b2a1d6c0dcda8a) used 512-dimensional embeddings and float32. We followed the [local conversion procedure](clap.md#install-and-verify-a-snapshot) to convert the verified CLAP binary into a safetensors file. The local conversion produced SHA-256 `abba8294f0c63d00eb3f8d998dacd16177cc5860cad3a11618e7f361a75587fe`.

The following PowerShell commands use the same verified audio catalog for all three neural configurations. Use a fresh index path for a different primary encoder. The full trace contains only opaque query keys and numeric scores. Keep it in the local cache. Omit `--trace` for an aggregate report.

```powershell
$env:OMNIMIND_GEMMA_DEVICE = "cuda"
$env:OMNIMIND_GEMMA_DTYPE = "bfloat16"
$env:OMNIMIND_GEMMA_BATCH_SIZE = "1"
$env:OMNIMIND_CLAP_DEVICE = "cuda"
$env:OMNIMIND_CLAP_BATCH_SIZE = "8"
$env:OMP_NUM_THREADS = "2"
$env:MKL_NUM_THREADS = "2"
$env:OPENBLAS_NUM_THREADS = "1"
$dir = "work/audio-captions"
foreach ($mode in @("hybrid","clap","off")) {
    python -m benchmarks.audio_captions --encoder gemma --audio-mode $mode --index "$dir/index-gemma" --trace --output "$dir/$mode.json"
    python -m benchmarks.audio_captions --download --audit-trace "$dir/$mode.json" --trace --output "$dir/$mode-audit.json"
}
foreach ($suffix in @("","-audit")) {
    python -m benchmarks.compare "$dir/hybrid$suffix.json" "$dir/off$suffix.json" --candidate-mode hybrid --reference-mode off --bootstrap 10000 --seed 42
    python -m benchmarks.compare "$dir/hybrid$suffix.json" "$dir/clap$suffix.json" --candidate-mode hybrid --reference-mode clap --bootstrap 10000 --seed 42
    python -m benchmarks.compare "$dir/clap$suffix.json" "$dir/off$suffix.json" --candidate-mode clap --reference-mode off --bootstrap 10000 --seed 42
}
```

The optional audit downloads only the three official Clotho metadata CSVs and one ESC-50 metadata CSV, pinned by SHA-256. Reuse them offline by omitting `--download`. The registered exclusion mask digest is `cb9c1ea717b5cfb515c1425b5cdddcba50d3b534a23ecc653ae02a29056be510`. A sensitivity report has its own fingerprint so a paired comparison cannot silently mix the two query populations. No model is needed to re-score a trace.

## Interpreting exposure

The [LAION-Audio-630K documentation](https://github.com/LAION-AI/audio-dataset/tree/main/laion-audio-630k) lists a filtered Freesound version that excludes FSD50K, along with an unfiltered version. [Wu et al., Table 6](https://arxiv.org/pdf/2211.06687#page=7) separately list 36,796 FSD50K examples and 3,839 Clotho examples among training sources. The dataset family itself is therefore represented in CLAP training. This evaluation uses the FSD50K evaluation split, and the split identity of every training example for these particular model weights has not been independently verified. [Wu et al., Table 8](https://arxiv.org/pdf/2211.06687#page=10) identify shared source recordings across several benchmarks. The [CLAP repository](https://github.com/LAION-AI/CLAP#pretrained-models) also describes checkpoint selection based partly on Clotho retrieval. The [unfused checkpoint card](https://huggingface.co/laion/clap-htsat-unfused) does not establish that a particular recording is absent from all training sources. We cannot establish that for Gemma either. These comparisons address a particular population of short written descriptions. They provide no official FSD50K classification result or broad audio leaderboard placement.

## Measured scores

The [aggregate JSON directory](../benchmarks/results/audio-captions/) includes both populations, paired comparisons and earlier runs. We measured all four configurations below with version 0.2.0. A report's `omnimind` field records the development version string at execution time. Several runs preceded the version bump to 0.2.0. The published 0.1.0 package did not ship the optional sound index.

| Queries | Configuration | Nonempty | Correct first | R@1 | R@5 | R@10 | MRR@10 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 256 | Gemma + CLAP | 256 | 118 | 46.09% | 84.77% | 91.02% | 0.621838 |
| 256 | Gemma | 256 | 25 | 9.77% | 25.39% | 33.59% | 0.157949 |
| 256 | CLAP | 256 | 113 | 44.14% | 83.98% | 91.02% | 0.605704 |
| 256 | Handcrafted | 20 | 1 | 0.39% | 1.17% | 1.56% | 0.006250 |
| 244 | Gemma + CLAP | 244 | 109 | 44.67% | 84.02% | 90.57% | 0.610070 |
| 244 | Gemma | 244 | 25 | 10.25% | 24.59% | 32.79% | 0.158340 |
| 244 | CLAP | 244 | 104 | 42.62% | 83.20% | 90.57% | 0.594168 |
| 244 | Handcrafted | 19 | 1 | 0.41% | 1.23% | 1.23% | 0.006148 |

Paired differences below are percentage points, with 95% bootstrap intervals in brackets. The candidate appears first. Each pair of systems used the same query identities and the same 256-recording gallery.

| Queries | Comparison | R@1 difference | R@10 difference |
| ---: | --- | ---: | ---: |
| 256 | Gemma + CLAP vs Gemma | +36.33 [+29.69, +42.97] | +57.42 [+51.17, +63.67] |
| 256 | Gemma + CLAP vs CLAP | +1.95 [+0.39, +3.91] | +0.00 [+0.00, +0.00] |
| 256 | CLAP vs Gemma | +34.38 [+27.73, +41.02] | +57.42 [+51.17, +63.67] |
| 244 | Gemma + CLAP vs Gemma | +34.43 [+27.46, +40.98] | +57.79 [+51.64, +63.93] |
| 244 | Gemma + CLAP vs CLAP | +2.05 [+0.41, +4.10] | +0.00 [+0.00, +0.00] |
| 244 | CLAP vs Gemma | +32.38 [+25.82, +38.93] | +57.79 [+51.64, +63.93] |

### Interpretation

On the 256-query primary set, adding the sound channel increased first-place hits from 25 to 118 compared with Gemma alone. CLAP alone achieved 113 first-place hits. Of the five queries on which the combined and CLAP-only systems differed at rank one, all five favored the combination. Both systems reached the same targets within ten results. The 244-query check retained those five differences.

The bootstrap resamples observed pairs, so it cannot generate a CLAP-only win at rank one when none was observed. As an additional diagnostic, we counted first-place disagreements and applied a two-sided exact McNemar test. With five discordant queries, the equal-win-probability calculation gives `2 × (1/2)^5 = 0.0625`. This small difference does not establish a reliable improvement over CLAP alone. The [primary](../benchmarks/results/audio-captions/paired-256.json) and [sensitivity](../benchmarks/results/audio-captions/paired-244.json) comparisons include the disagreement counts alongside the bootstrap summaries. To reproduce the diagnostic, align the per-query `hit@1` indicators by ID in each private trace, count the two kinds of disagreement, and run `scipy.stats.binomtest(candidate_only, candidate_only + reference_only, 0.5).pvalue`.

### Changes after the first evaluation

We reviewed two earlier hybrid runs. The first combined candidates from separate shortlists. The second combined scores across all eligible audio windows before taking the top candidates. In that second run, an all-zero window was still eligible under the primary encoder alone and bypassed the weighted audio score. Compared with the first run, the target dropped by one position for 77 of 256 queries within the measured rank range.

The correction **followed inspection of the results**. We counted one all-zero window among 534 windows, lasting about 6.55 seconds. Its parent recording also contained two audible windows. Hybrid audio retrieval now skips the silent window while preserving all recordings, queries, weights and thresholds. We reran all three neural configurations against the same 256 indexed documents. We also rebuilt the handcrafted index. The per-query scores for Gemma alone, CLAP alone and the handcrafted baseline each matched all 256 results from their earlier runs. This is a regression measurement on an inspected sample. It needs confirmation on new data.

The table preserves the earlier paired R@1 differences against Gemma. See [256-query history](../benchmarks/results/audio-captions/history-256.json) and [244-query history](../benchmarks/results/audio-captions/history-244.json) for the other metrics.

| Queries | Earlier hybrid implementation | Correct first | R@1 | Difference vs Gemma, points [95% interval] |
| ---: | --- | ---: | ---: | ---: |
| 256 | First candidate union | 115 | 44.92% | +35.16 [+28.52, +41.80] |
| 256 | First exact fusion | 92 | 35.94% | +26.17 [+19.92, +32.81] |
| 244 | First candidate union | 106 | 43.44% | +33.20 [+26.23, +40.16] |
| 244 | First exact fusion | 86 | 35.25% | +25.00 [+18.44, +31.15] |

## 中文说明

本实验使用 [FSD50K 评估集](https://zenodo.org/records/4060432) 的 256 条原始录音和上传者本人写的描述。只选择标为 CC0 的录音，每位上传者最多一条。数据集整体使用 CC BY 4.0。入库时不提供标题、标签、文件原名或描述。检索按录音去重，未返回结果也算未命中。

256 条描述中，Gemma 单独检索首位命中 25 条，CLAP 命中 113 条，组合检索命中 118 条。为评估跨数据集重叠的影响，按预先登记的规则去除 12 条与 Clotho 或 ESC-50 同源的查询，仍使用相同的 256 条候选录音。剩余 244 条查询中，三种配置分别命中 25、104 和 109 条。CLAP 训练资料包含 FSD50K 和 Clotho，无法据此宣称测试完全独立。

组合方式比 CLAP 多命中 5 条，前十名命中率相同。仅凭这 5 条差异无法证明组合方式稳定领先。测试过程中发现一个全零静音片段在融合时绕过了声音评分。修复后复用原库重跑，保留了全部录音与查询。最终组合结果属于观察问题后的回归验证，还需要新数据复核。文中早期的 0.1.0 是测量时开发分支的版本号，已发布的 0.1.0 没有此声音索引。
