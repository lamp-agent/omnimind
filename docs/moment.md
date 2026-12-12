# Finding a video and a time range

A text request is searched across a library of 16 videos. A correct positive answer must identify the recording **and** the time interval. The evaluator uses the retrieval track from [MomentBench 0.2.5](https://github.com/mixpeek/momentbench/releases/tag/v0.2.5), with a smaller candidate corpus. These are local measurements on that subset. The corpus differs from the full release and from the per-domain leaderboards.

## What the evaluation includes

The [pinned dataset](https://huggingface.co/datasets/Mixpeek/momentbench/tree/8f84c4659ec0c7e1e78c8b40cfff4651972c395e) identifies the videos and provides machine-generated labels. We used the two **scored** NASA query files from the release. The authors used multiple models for review. The labels still await human review. An event may have other valid matches outside its published interval.

| Subset | Videos | Positive queries | No-answer queries |
| --- | ---: | ---: | ---: |
| Aerospace | 12 | 126 | 15 |
| Robotics | 4 | 7 | 9 |
| Combined | 16 | 133 | 24 |

The selected H.264 videos occupy 660,651,809 bytes and span 2,218.49 seconds in the manifest. All 16 contain a nonzero AAC audio track and no embedded subtitles. Some individual shots can be silent. All 157 queries search **all 16 videos**. The corpus includes distractors. With only seven positive robotics queries, small count changes can move the robotics score substantially.

The evaluator pins the [release manifest](https://huggingface.co/datasets/Mixpeek/momentbench/blob/8f84c4659ec0c7e1e78c8b40cfff4651972c395e/release/0.2.5.json) hashes for the asset manifest and scored query files. It checks every selected asset's byte count, SHA-256, media streams, audio presence and duration before indexing. It retains both public and rolling questions. It skips a positive question if its reference video was excluded. It never changes such a question into an abstention test. The original 24 no-answer cases remain exploratory because the candidate set is smaller.

## Raw retrieval results

OmniMind 0.2.0 split the 16 videos into 899 windows. Of the 133 positive queries, **104** have at least one indexed window with sufficient overlap to count as a correct result. Even a perfect ranking restricted to these windows could reach at most **78.20%** Recall@1. The other 29 questions require different boundaries.

| System | Positive R@1 | Positive R@5 | Mean best tIoU | Right video in first five | Correct abstentions |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Local CPU](../benchmarks/results/moment/local-v2.json) | 1/133 | 3/133 | 0.0311 | 43/133 | 2/24 |
| [EmbeddingGemma 2](../benchmarks/results/moment/gemma.json) | 49/133 | 85/133 | 0.6108 | 126/133 | 0/24 |

Gemma located the target interval first on **36.84%** of positive queries and in the first five on **63.91%**. A bootstrap over the 15 videos with positive queries gives a 95% interval of 30.15%–42.67% for Recall@1. The correct source appeared in the first five results 126 times. In 41 of those cases no returned interval met the overlap threshold. Gemma returned a result for every near miss. This setting needs an independent abstention policy before it can reliably answer whether footage is missing.

| Query type | Local top-one successes | Gemma top-one successes |
| --- | ---: | ---: |
| Single visual shot | 1/84 | 33/84 |
| Narration and visuals | 0/25 | 15/25 |
| No matching moment | 2/24 | 0/24 |
| Ordered multi-shot event | 0/24 | 1/24 |

Both catalogs had identical source hashes, positions, start and end times across all 899 windows. All stored evidence text fields were empty. Gemma used a single NVIDIA RTX 4090 with a PyTorch allocation limit of 9% of device memory. Peak allocated GPU memory was about 1.67 GiB. The two runs used a shared Windows machine, so recorded durations are unsuitable for hardware comparisons.

The CPU run was checked against the release's scoring functions by independently rescoring all 157 search results. Hit decisions matched at tIoU 0.3, 0.5 and 0.7. The aggregate overlap and both bootstrap intervals also matched. The same checks passed on 150 synthetic cases including abstentions and missing predictions.

## Retrieving ordered events

We compared the raw Gemma search with [`KnowledgeBase.moments`](../src/omnimind/moments.py) using the same 899 windows and the same 157 questions. For example, a request to find a countdown followed by liftoff can span two camera shots. The method separates explicit sequence cues into two to four events. It retrieves up to 100 candidates per event and looks for an ordered path within a single recording. Each step allows up to two intervening windows and a gap of at most three seconds. A path must score higher than the same windows in reverse order. The returned span runs from the first supporting window to the end of the last. Queries without a detected sequence use ordinary dense retrieval.

The [paired report](../benchmarks/results/moment/gemma-moments.json) records the development build's version string (0.2.0) and SHA-256 of [`moments.py` in v0.3.0](https://github.com/lamp-agent/omnimind/blob/v0.3.0/src/omnimind/moments.py) (`ba6331f3…ca153`). The later [optional score threshold](moment-calibration.md) defaults to off. The method was developed after inspecting the raw baseline. The public split informed the parser, including a correction for duplicate cues describing a single cut. We froze the parser before running ordered retrieval on the rolling split. Both splits ship with the dataset and the raw baseline had already been measured on both. This is an exploratory comparison.

| Positive queries | Videos with targets | R@1 raw → ordered | Change in points (95% CI) | R@5 raw → ordered | Change in points (95% CI) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Public | 12 | 40/105 → 60/105 | +19.05 [10.53, 23.48] | 72/105 → 91/105 | +18.10 [10.00, 23.91] |
| Rolling | 3 | 9/28 → 12/28 | +10.71 [0.00, 22.22] | 13/28 → 17/28 | +14.29 [0.00, 33.33] |
| Combined | 15 | 49/133 → 72/133 | +17.29 [9.72, 21.86] | 85/133 → 108/133 | +17.29 [10.64, 23.38] |

Ordered retrieval localized **54.14%** of positive queries at rank one and **81.20%** within the first five results. The change was largest on ordered multi-shot questions, with top-one hits rising from 1 to 15 out of 24 and top-five hits from 3 to 20. Mean best tIoU increased from 0.6108 to 0.7372. Both systems found the right video within five results on 126 positive queries and both returned false matches on all 24 no-answer queries. A span can join multiple windows, so the single-window ceiling does not apply to this method.

We reran raw dense search through the same catalog and reproduced every original aggregate. The paired intervals resample videos with replacement 2,000 times, using seed zero. They describe the change in the share of successful queries, in percentage points. Across both splits, 24 top-one decisions improved and one regressed. Top-five decisions improved on 23 questions and regressed on none. Only three videos have rolling positives. Both intervals for that split include zero, so the evidence for improvement on new videos is limited.

## Source and reuse

The corpus comes from NASA, with credits including NASA/Ames Research Center, NASA/JPL-Caltech and NASA/JPL-Caltech/ASU/MSSS. See [the per-asset credits](https://huggingface.co/datasets/Mixpeek/momentbench/blob/8f84c4659ec0c7e1e78c8b40cfff4651972c395e/ATTRIBUTION.md), [NASA media guidelines](https://www.nasa.gov/nasa-brand-center/images-and-media/) and the [JPL use policy](https://www.jpl.nasa.gov/jpl-image-use-policy/). This use is for local research and factual reporting. No endorsement by NASA, JPL or affiliated institutions is implied. Third-party material, publicity, logo and commercial-use restrictions can apply. Review the original sources before using any assets elsewhere.

The upstream manifest marks all 20 NASA videos as confirmed public-domain assets. Four original NASA metadata records also flag music licensing. We excluded these videos before running any retrieval experiment.

| Omitted asset | Publisher metadata |
| --- | --- |
| Artemis I launch recap | [NASA record](https://images-assets.nasa.gov/video/Artemis%20I%20Launches%20to%20the%20Moon%20%28Official%20NASA%20Recap%29/metadata.json) |
| Twin rover | [NASA record](https://images-assets.nasa.gov/video/JPL-20201006-M2020f-0001-Twin%20Rover%20Gets%20to%20Work/metadata.json) |
| VIPER lander exit | [NASA record](https://images-assets.nasa.gov/video/VIPERMoonRoverEgressTest/metadata.json) |
| VIPER slope testing | [NASA record](https://images-assets.nasa.gov/video/GRC-2022-CM-0102/metadata.json) |

Mixpeek maintains [MomentBench](https://github.com/mixpeek/momentbench). Its benchmark code is Apache-2.0. The videos retain their source-specific terms. OmniMind publishes the adapter and aggregate measurements only. Keep downloaded assets, source metadata, query files and local catalogs private. Do not use benchmark questions for training.

## Reproduction

Use a checkout with the main dependencies installed. The optional download fetches the selected videos, manifest, attribution file and two scored query files from the pinned publisher snapshot. It does not retrieve the omitted videos. Reserve space for both the corpus and a copy in each retained catalog.

```sh
python -m benchmarks.moment --download --prepare-only
python -m benchmarks.moment --encoder local --index work/video-time/index-local --output work/video-time/local.json
```

For the neural run, follow [the Gemma setup](gemma.md). The recorded configuration uses the pinned EmbeddingGemma 2 checkpoint, CUDA, BF16 and a batch setting of one. Configure the local model directory separately. An example in PowerShell follows.

```powershell
$env:OMNIMIND_GEMMA_DEVICE = "cuda"
$env:OMNIMIND_GEMMA_DTYPE = "bfloat16"
$env:OMNIMIND_GEMMA_BATCH_SIZE = "1"
$env:HF_HUB_OFFLINE = "1"
python -m benchmarks.moment --encoder gemma --index work/video-time/index-gemma --output work/video-time/gemma.json
python -m benchmarks.moment --encoder gemma --index work/video-time/index-gemma --moments --paired --output work/video-time/gemma-moments.json
```

The second command requires a checkout with the moment retrieval API. It calls `kb.moments` and then reruns `kb.search` in dense mode for the paired comparison. Use `--split public` to evaluate only the development split or `--split rolling` to evaluate only the rolling split. Both are included by default. Either split searches all 16 videos. The evaluator saves aggregate metrics only.

The cache defaults to `work/video-time`. Override it with `--root`. Without `--download`, an invalid or absent asset fails validation offline. Use a dedicated `--index` path and resume with the same encoder and extraction settings. Choose a fresh output filename for each run. Omit `--index` for a disposable catalog. The CLI also accepts `--asr PATH` for an explicitly selected local [speech model](enrich.md) with English transcription, and `--mode hybrid` for an independent retrieval experiment. Keep those runs in separate reports.

## Protocol and diagnostics

- Every file is ingested with a neutral title and an opaque content digest as source key. The evaluator sorts the gallery by digest. Only the request text enters search. The system receives no source hint, tier, reference interval, hard negative, original caption or query-specific video filter.
- Raw runs use exact dense search. No OCR, external descriptions, Whisper transcripts, external reranker or CLAP channel is enabled. The video reader supplies time-ordered frames and the synchronized audio for each scene or window. The engine returns up to five ranked **windows**, including multiple windows in one video. No boundary expansion or interval merging is applied.
- The adapter follows [the official scoring rule](https://github.com/mixpeek/momentbench/blob/a1ee7f43e8532b247c78c39d38830260a91f7f04/momentbench/eval/scoring.py). Different video IDs get zero temporal intersection over union (tIoU). Within a video, divide the overlap duration by the duration of the union. A hit requires tIoU of at least 0.5. Recall@1 considers only the first prediction. Recall@5 checks the first five. Mean best tIoU uses the best of these five.
- For a no-answer question, only an explicitly empty list counts as a hit. Its score for best tIoU is then one, otherwise zero. Failed queries remain in the denominator with zero credit. The positive subset is the main localization measure. The all-query measure mixes localization with abstention.
- The [protocol](https://github.com/mixpeek/momentbench/blob/a1ee7f43e8532b247c78c39d38830260a91f7f04/docs/protocol.md) also specifies tIoU cutoffs of 0.3 and 0.7 for Recall@1. The report separates tiers 1–4, covering a single visual shot, narration with visuals, a near miss with no answer, and an ordered multi-shot event. We use one trial per question, with no hosted model calls or API token charges.
- Recall@1 intervals use 2,000 percentile bootstrap resamples with seed zero. The positive subset includes a second interval resampling complete source videos. A small number of videos limits generalization. Public recordings can overlap model training data.
- Two **additional diagnostics** count positives whose source video appeared anywhere in the first five results and positives with any indexed window capable of tIoU ≥ 0.5. The latter is an upper bound for a retriever restricted to the stored boundaries. It uses labels only after every search has run. Neither diagnostic earns localization credit.

## 中文解读

此评测要求同时找到视频与时间段。16 条 NASA 视频均有音轨，检索时不提供目标文件名、参考时间、字幕或题型。核心指标只统计 133 条有答案的问题，另有 24 条无答案问题考查能否留空。标注由模型生成和复核。素材筛选和候选库与完整排行榜不同，不能直接横向比较。

Gemma 原始检索在 133 个正例中有 126 次把正确视频排进前五名，其中 85 次也找对了时间段。在同一索引上按事件顺序拼接相邻片段后，首位命中从 49 次增至 72 次，前五命中从 85 次增至 108 次。24 道跨镜头顺序题的首位命中从 1 次增至 15 次。两种方法在 24 道无答案题上均未留空，不能据此判断某段素材是否存在。

开发时参考了 public 子集，修复了两个转场提示指向同一次镜头切换时的误拆。之后冻结方法再测 rolling 子集，其 28 个正例只涉及 3 条视频，两项增益区间都包含零。尚需更多独立视频检验泛化能力。
