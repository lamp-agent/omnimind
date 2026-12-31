# When similar recordings compete · 跨视频得分差

An exploratory replay on the existing [16-video subset](moment.md) tests whether adding the gap to a competing video improves the [peak cutoff](moment-calibration.md). It compares selection rules for search results. Neither rule checks the actual frames or audio.

## Protocol v1

1. Use the existing Gemma BF16 question and video-window embeddings. For the full question, take the first 100 dense hits among the same 899 windows, without ASR, OCR, reranking or an audio specialist. Use product scores rounded to seven decimal places. Keep the original top five for scoring. Retain the ordered comparison on the public split only. The stored rolling vectors include full questions only.
2. The baseline decision score is the highest full-question similarity. The proposed score adds half the difference between that value and the highest similarity for another recording in those 100 hits. If no other recording appears, add zero. The score can exceed one. There is no query type, title, domain, label or source prior. Passing the cutoff cannot change the ranked list.
3. Use the public split for calibration. Each rule has the same nominal rejection budget of 10% of positive questions. Its cutoff is the tenth lowest score among 105 public positives, using the order statistic `floor(0.1 × (n + 1))` and accepting ties. Also recalibrate without each source in turn, excluding questions derived from that source. For rolling, apply the cutoffs fixed on public.
4. Count top-one and top-five hits across **all** positives at temporal intersection over union ≥ 0.5. Count correct empty responses out of all negatives and separately for negatives derived from a recording that is in the gallery. Show results without either cutoff alongside both calibrated rules. The paired uncertainty intervals on public use 2,000 source-cluster resamples with seed zero and fixed cutoffs. Source metadata enters grading only. Do not train on these questions.
5. A candidate replacement must block more negatives from recordings present in the public gallery, retain at least as many top-five positive localizations on both tasks and preserve this advantage when each source is left out. It must also avoid additional positive losses or false returns on the small rolling check. Passing this screen would still require new data before changing the default.

The previous peak calibration, aggregate split outcomes and individual feature diagnostics were known when this comparison was designed. No weight sweep or rolling-based threshold choice is planned. Rolling has only 28 positives from three videos and two negatives. This experiment cannot establish a general production threshold.

### Archived inputs

| Matrix | SHA-256 |
| --- | --- |
| public | `7589aee1488ec2d6f1531fb942827bfdb70b56f640c8dc9ce0bee48192ee23d5` |
| public event clauses | `f5896f1f1dc6fa681c68dc16ac14e4fdadf99e166b50719aaa4feb5910e71e3e` |
| rolling | `3da5cc19beba615d1befcb1a109fabf0094b0d1dfc034959d9b396374259a6ed` |

The original benchmark questions, media and stored vectors stay local. The archived clause recorder split a compound transition into three parts on two public questions. Use the first and third embeddings only after checking both clause texts against the current two-event parse. Reproduce the original ungated scores before comparing rules.

## What changed

The cross-video gap let **one more near miss through** on the 12 public negatives from recordings in the gallery. It recovered one more positive at rank five for dense search. On the ordered task, the top-five count stayed at 84 and fell to 83 when leaving out one source at a time. The rule failed the replacement criteria. The default search keeps its existing behavior.

| Public rule | Positives returned / 105 | Dense hits at 1 / 5 | Ordered hits at 1 / 5 | Empty negatives / 22 | Empty with source present / 12 |
| --- | ---: | ---: | ---: | ---: | ---: |
| No cutoff | 105 | 40 / 72 | 60 / 91 | 0 | 0 |
| Peak ≥ 0.7507319 | 96 | 38 / 66 | 58 / 84 | 13 | 6 |
| Peak plus half-gap ≥ 0.75790395 | 96 | 39 / 67 | 58 / 84 | 12 | 5 |
| Peak, leave one source out | 96 | 38 / 66 | 58 / 84 | 13 | 6 |
| Peak plus half-gap, leave one source out | 95 | 39 / 67 | 57 / 83 | 12 | 5 |

The paired 95% intervals for the change from peak to peak plus half-gap include zero. Dense recall at five changed by +0.95 percentage points (0 to +2.04), ordered recall at five by 0 points (−2.88 to +1.98), and rejection for negatives with the source present by −8.33 points (−33.33 to 0). These intervals hold the calibrated cutoffs fixed. They do not include uncertainty from fitting those cutoffs.

On rolling, both rules retained 27/28 positives, found 9/28 at rank one and 13/28 at rank five, and returned empty results for 1/2 negatives. Ungated dense search had the same hit counts, kept all 28 positives and returned a result for both negatives.

## Reproduce

Build a fresh index for the installed version following the [BF16 setup and benchmark commands](moment.md). Keep the same local encoder, corpus and model configuration. The following command checks the index and runs full questions on both splits and the ordered search on public.

```sh
python -m benchmarks.moment_margin --index work/video-time/index-gemma --output work/video-time/margin.json
```

For a local archive containing the three exact matrices listed above, replace `--index work/video-time/index-gemma` with `--archive work/video-time/dense-020`. This reproduces the table without loading a model. The command also needs the pinned question files and sample manifest. The archive is local. Regenerating the embeddings with a different runtime may produce slightly different scores.

[Aggregate report and paired intervals](../benchmarks/results/moment/margin.json)

## 中文解读

完整问题的最高分与其他视频最强匹配之间的差距，能不能帮助区分近似画面？本次固定在最高分上加一半跨视频分差，两个方法分别用公开组 105 道正例的第 10 个低分作门槛，保留同分结果。统计拦截了多少无答案题，也统计因此少找回了多少正确片段。按来源留一重算时，同一视频衍生的题目一起留出。滚动组只有 2 道无答案题，只能作为有限检查。

跨视频分差没有达到替换标准。最容易误判的 12 道近似题都来自库中已有的视频，单用最高分可拦下 6 道，加分差后只拦下 5 道。顺序检索的前五命中数从无门槛时的 91 道降到两种门槛下的 84 道。按来源留一重算后，加分差的方法只保留了 83 道。各项差异的区间都包含零，当前结果支持保留原有搜索设置。
