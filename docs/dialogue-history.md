# Searching with earlier user questions

[Try it in Chat](chat.md#search-with-earlier-questions) · [Aggregate report](../benchmarks/results/dialogue-history.json) · [Previous source experiment](dialogue-retrieval.md)

The words in an earlier question can help when a user leaves out the subject of a follow-up. They can also bring back the wrong manual when the topic changes. We compared both effects on the same 3,269 eligible English validation turns of [MultiDoc2Dial](https://aclanthology.org/2021.emnlp-main.498/). Our target is the number of turns where **five returned chunks together contain all annotated intervals at their original document positions**.

## Results

The two-query method keeps the first two results from the current question. It fills the other three slots with distinct results from a second query containing the current question and up to three earlier user questions. This is the primary method. The reference mixes the top source predicted for the previous user question into the current ranking. It has access to the preceding user question. The new method can use two additional user questions. The comparison measures the combined effect of those inputs and the retrieval policy.

| Retrieval policy | All 3,269 | Same document, new spans (2,301) | Repeated span (85) | Switch (883) |
| --- | ---: | ---: | ---: | ---: |
| Current question alone | 1,157 | 723 | 26 | **408** |
| Current and previously predicted source | 1,289 | 888 | 35 | 366 |
| Concatenate one earlier question | 1,412 | 1,019 | 48 | 345 |
| Concatenate up to three earlier questions | 1,441 | 1,090 | 56 | 295 |
| Two current, three using one earlier question | 1,458 | 1,024 | 45 | 389 |
| **Two current, three using up to three earlier questions** | **1,538** | **1,104** | **52** | **382** |
| Three current, two using up to three earlier questions | 1,505 | 1,057 | 47 | 401 |
| Two current, one using one earlier, two using up to three earlier questions | 1,567 | 1,126 | 51 | 390 |

The primary method increased overall coverage from **39.43% to 47.05%** against the predicted-source reference. It gained 435 turns and lost 186, a net gain of 249. The paired difference was +7.62 percentage points with a 95% interval of [+6.00, +9.16]. We sampled 661 entire dialogues 5,000 times with replacement and seed 20261213. Intervals use the turn-weighted differences within each draw. On switches alone the gain over the predicted-source reference was 16 turns, with an interval of [−0.11, +3.85] percentage points across 536 dialogues. This includes zero.

The comparison with the current question alone shows the cost of adding history. Overall coverage increased by 381 turns (+11.65 points, interval [+9.89, +13.38]). On source switches, 41 turns gained full coverage and 67 lost it, for a difference of −2.94 points [−5.21, −0.68]. For a clear change of subject, try the current question alone. For an explicit request to stay with a particular file, use [source selection](chat.md#http) and retain the restriction.

The largest total in this table came from a three-query variation. Another variation recovered 401 switches. Both were exploratory. We kept the preselected two-query method in the product. The earlier source experiment on this validation set motivated this study. The figures and intervals do not provide an independent test of model selection or a claim about generated answers, multilingual quality or an official benchmark score.

## How to reproduce

Prepare the [pinned archive](dialogue-retrieval.md#reproduce) under `work/md2d`. Please follow that page's data attribution and terms. Then run the [history comparison](../benchmarks/dialogue_history.py) from a development checkout.

~~~sh
python -m benchmarks.dialogue_history --root work/md2d > work/md2d/history.json
~~~

The ranker receives all 4,496 user turns in order. It tracks each conversation separately and retains up to three questions, including turns that will later be excluded from scoring. It receives no agent utterances, prior answers or annotated source IDs. For each expanded query the current question comes first. Prior questions follow on separate lines, newest first. The two current leaders retain their original order. Each subsequent pool contributes the requested number of unseen hits. If a pool runs out, earlier pools supply any remaining slots in order. All policies returned 16,345 results in the scored population.

The evaluator indexes the same 488 documents as the [previous experiment](dialogue-retrieval.md). It uses the exact local-v2 configuration. Before scoring, it checks every history result order against independent ordinary searches. The digest covers the original document coordinates for all policies and user turns. No prior question can itself satisfy a reference. The loader validates annotations up front. Only the scoring stage uses the reference intervals to group and grade rankings. A repeated span means at least one identical interval appears in adjacent reference sets. New spans can still overlap earlier intervals. A switch means the adjacent agent replies cite disjoint document sets. Of 883 switches, 213 return to a document cited earlier and 670 introduce one that has not yet appeared. The topic can stay the same.

## 中文摘要

把本轮问题单独查一次，再把它和最近最多三次用户提问一起查一次。前两个位置优先保留本轮结果，余下位置补充去重后的证据。在 3,269 轮英文追问中，选定方法有 1,538 轮在前五条内找全原文。上轮预测来源与全库混合查找为 1,289 轮。只查当前问题为 1,157 轮。

切换文档时，单查本轮问题找全了 408 轮，选定方法为 382 轮。开启历史前，先确认此前的问题仍与当前主题相关，且允许再次发送。评测只核对资料中的原文区间，未评估最终答案。
