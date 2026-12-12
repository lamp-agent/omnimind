# When to return no video result

A near miss can look convincing even when the requested event never happens. The optional `min_query_score` argument to `kb.moments` trades some correct matches for fewer false positives. It is disabled by default. **0.75 is an example from one collection.** A similarity score is not a probability that the event occurred.

```python
hits = kb.moments(
    who,
    "a countdown followed by liftoff",
    collection="launches",
    limit=5,
    min_query_score=0.75,
)
```

The cutoff applies to the best **dense match for the entire query** over audio and video that the caller can access. This comparison uses the returned score rounded to seven decimal places. With a positive cutoff, the method returns an empty list when the full-query search is empty or its highest score falls below the cutoff. Equality passes. If the query describes multiple events, checking the full query adds a search. The ordered span has its own score based on the matches for individual events and the gaps between them. Comparing that score to the cutoff would test a different rule.

## What we measured

We used the same 16 videos, 899 video windows and 157 questions as the [MomentBench subset](moment.md). The [aggregate calibration report](../benchmarks/results/moment/calibration.json) uses the original 0.2.0 development index, EmbeddingGemma 2 with BF16 and exact dense search. OCR, speech transcription, translation, external descriptions, CLAP and reranking were off. We replayed the saved query vectors against the local index, then applied each cutoff to the returned lists. This measures the rule offline. The original run predates the optional API argument.

The public split was used for development. For a rejection budget `a`, sort the peaks of the `n` answerable development questions. Use the score at one-based position `floor((n + 1) * a)`, or zero when the position is zero. This is an empirical operating point. Ties, empty results and changes to the corpus can change the realized rate. Each positive question stays in the recall denominator, including questions that receive no result. A false positive is a no-answer question that receives any result.

| Public cutoff | Positive queries answered | False positives | False positives with source present | Dense hits at 1 / 5 | Ordered hits at 1 / 5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Disabled | 105/105 | 22/22 | 12/12 | 40 / 72 | 60 / 91 |
| 0.7263050 (5%) | 101/105 | 17/22 | 10/12 | 39 / 69 | 59 / 87 |
| 0.7507319 (10%) | 96/105 | 9/22 | 6/12 | 38 / 66 | 58 / 84 |
| 0.7602522 (20%) | 85/105 | 7/22 | 5/12 | 36 / 62 | 51 / 75 |
| 0.7500000 (example) | 96/105 | 9/22 | 6/12 | 38 / 66 | 58 / 84 |

The primary 5% setting stopped five false positives and lost four ordered top-five hits. The 10% setting stopped 13 false positives and lost seven ordered top-five hits. Its aggregate counts were unchanged when each reference video's questions were left out of threshold fitting in turn. The gallery remained fixed. The example value of 0.75 was chosen after examining the public scores.

The benchmark's no-answer queries alter details of existing scenes. Four videos were excluded during licensing review, so the original scene's video was missing for 10 of the 22 public near misses. We report the remaining 12 separately. The area under the ROC curve for distinguishing positive queries from near misses using peak score was 0.793 overall on public and 0.711 with those 12 near misses. Source identity is used for grouping and reporting only.

## Limited validation on other videos

We froze the four thresholds before evaluating their effect on rolling questions. Earlier work had already measured the unfiltered baselines on both splits. The rolling positives cover three source videos. Both rolling near misses have their original video in the gallery. These source groups were absent from development questions.

| Rolling cutoff | Positive queries answered | False positives | Dense hits at 1 / 5 |
| --- | ---: | ---: | ---: |
| Disabled | 28/28 | 2/2 | 9 / 13 |
| 0.7263050 | 28/28 | 2/2 | 9 / 13 |
| 0.7507319 | 27/28 | 1/2 | 9 / 13 |
| 0.7602522 | 24/28 | 1/2 | 8 / 12 |
| 0.7500000 | 27/28 | 1/2 | 9 / 13 |

The rolling cache contained full-query embeddings only. Ordered-path results with a cutoff were evaluated on public only. With two rolling negatives, a single decision changes the measured false-positive rate by 50 percentage points. These observations cannot establish a reliable false-positive rate for another collection.

## Reproduce locally

Start with the [local MomentBench setup](moment.md#reproduction) and the same encoder configuration for every command. Use the current checkout to build a dedicated index. If you already have a complete matching index, skip the first command. Keep the media and query files local. The calibration tool reads the prepared, hash-verified dataset, queries the local index and writes aggregate counts only.

```sh
python -m benchmarks.moment --encoder gemma --split public --index work/video-time/index-gemma
python -m benchmarks.moment_calibration --index work/video-time/index-gemma --split public --moments --fit 0.05 0.10 0.20 --fixed 0.75 --output work/video-time/public-calibration.json
python -m benchmarks.moment_calibration --index work/video-time/index-gemma --split rolling --fixed 0.726305 0.7507319 0.7602522 0.75 --output work/video-time/rolling-validation.json
```

The two reports correspond to the `public` and `rolling` sections in the saved JSON. A different model, precision, library version or video segmentation can shift score distributions. Use `--encoder local` with a separate matching index for an independent experiment. The tool accepts `--fit` only on public and requires preselected cutoffs for rolling.

## 中文解读

`min_query_score` 默认关闭。它检查完整问题与有权访问的音视频窗口之间的最高稠密检索分。分数低于阈值时返回空列表。顺序检索另有跨片段组合得分，两种分数用途不同。

0.75 是观察开发集后选取的示例。在 public 上它拦下 22 道无答案题中的 13 道，同时使 105 道正例的顺序检索前五命中从 91 降到 84。原片仍在库的 12 道近似负例中，仍有 6 道误报。rolling 只验证了全句稠密检索，只有 2 道无答案题。部署前应按实际语料、权限和误报成本重新标定，保留独立来源验证。空结果只表示没有返回满足条件的证据。
