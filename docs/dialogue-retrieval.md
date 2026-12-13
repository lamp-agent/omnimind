# Finding evidence for a follow-up question

[Use the conversation features](chat.md) · [Aggregate results](../benchmarks/results/dialogue-retrieval.json)

When a user stays with the same manual, the source of the previous answer can narrow the search. A new question may need a different document. To test both cases we used [MultiDoc2Dial](https://aclanthology.org/2021.emnlp-main.498/) by Song Feng, Siva Sankalp Patel, Hui Wan and Sachindra Joshi (EMNLP 2021). We checked whether the top five text chunks cover **all** the reference spans, in their correct documents and at their annotated positions. One complete interval must fit inside a returned chunk. Several required intervals can come from different chunks.

## Validation results

Each row has the same five-result limit. The first three rows use no annotated source as a query input. The final two are diagnostics in which the previous source document is already known from the prior agent's human annotation. The dataset does not establish that a user received that reference.

| Input and search policy | All 3,269 | Same source, new spans (2,301) | Repeated span (85) | Different source (883) |
| --- | ---: | ---: | ---: | ---: |
| Current question across the whole library | 1,157 | 723 | 26 | 408 |
| Only the top document predicted for the preceding question | 642 | 603 | 24 | 15 |
| Predicted source plus the whole library | **1,289** | 888 | 35 | 366 |
| Only the previous annotated source | 1,935 | 1,866 | 69 | 0 |
| Annotated source plus the whole library | 1,948 | 1,531 | 58 | 359 |

The primary comparison added **132 fully covered turns** (35.39% to 39.43%). Coverage improved on 258 turns and regressed on 126. The paired difference was +4.04 percentage points, with a 95% bootstrap interval of +2.87 to +5.18 points. We sampled 661 whole dialogues with replacement 5,000 times, retaining every eligible turn and computing the turn-weighted difference in each draw. The random seed was 20261213. This interval describes this validation population. Other query mixes and library sizes can change the trade-off.

The main gain came from 165 additional turns with new spans in the same document and nine with a repeated span. On document switches, complete coverage fell from 408/883 to 366/883. Of these 883 switches, 213 returned to a document cited earlier in the dialogue. The five-result budget is a maximum. Both mixed lists and ordinary search returned all 16,345 slots, while the predicted-only and given-only policies returned 14,093 and 13,288 chunks respectively.

The previous question's first hit matched its annotated document on only 1,007 of 3,269 turns. Blindly restricting the next search to that prediction dropped coverage to 642. Even with perfect knowledge of the preceding source, restricting the search to it misses every switch. Conversely, mixing in other documents costs 335 complete matches when a new span in the known document was needed. The desk therefore keeps the user's explicit limit. An agent can choose a wider retrieval policy **only when the user has not restricted the search to those sources**.

## What the service does

The [production search](../src/omnimind/followup.py) and the [evaluation](../benchmarks/dialogue_retrieval.py) use the same scope checks. Given evidence IDs, the server resolves the current parent revisions in a read snapshot. A missing, stale or disallowed ID fails the request. Within the authorized collection, the wider option asks for two candidate lists of up to five chunks each. It visits the global leader first, then the first two hits within the cited sources, then the remaining global hits, then any remaining source hits. It skips repeated evidence IDs and stops after five. It never uses different query text for the two searches. This preserves the ordinary global top result whenever one exists, so the primary metric is coverage at five. A wider query can cost more computation.

The experiment indexes all 488 documents in a fresh local-v2, exact-search library. It uses original body text, neutral titles and opaque source keys. The current user utterance is the sole search text. For the predicted condition, a separate global search of the preceding user utterance supplies the leading evidence ID. There is no answer model or recursive propagation of earlier predictions. In the given-source conditions, the first indexed chunk of the annotated prior document supplies the revision ID. The annotated location within that document is never used to rank a passage.

The validation set contains 4,496 user turns. We exclude 69 without an immediate agent reply and 226 followed by a no-solution response. Of 4,201 remaining turns, 660 begin a dialogue and 272 lack a usable immediately preceding agent reference. This leaves 3,269 turns with both reference sets. A grounded agent turn may be a clarification. The diagnostic measures **retrieval of evidence**, not the correctness of a generated response, refusal quality or the official dialogue task. The preceding user utterance and the immediately preceding agent utterance are separate anchors. Consecutive turns by the same speaker need not form a one-to-one question and response pair. The original documents are English text. A source change can occur within a topic.

## Reproduce

Follow the [project data guide](https://doc2dial.github.io/multidoc2dial/data_readme.html). The [IBM data card](https://huggingface.co/datasets/IBM/multidoc2dial/blob/1108a969d076f04c7367f0c2427d1c5d6d6bdaa0/README.md) has differing license statements in its metadata and prose. Check the terms before reuse. Only code, checksums and aggregate measurements are included here. Keep the archive, source text, dialogue IDs and raw rankings outside version control.

~~~sh
mkdir -p work/md2d
curl -fL --max-filesize 6868509 -o work/md2d/multidoc2dial.zip https://doc2dial.github.io/multidoc2dial/file/multidoc2dial.zip
python -m benchmarks.dialogue_data --root work/md2d
python -m benchmarks.dialogue_retrieval --root work/md2d > work/md2d/report.json
~~~

The [loader](../benchmarks/dialogue_data.py) checks the archive size, SHA-256 and both input members before parsing. Each hit is mapped to the exact source substring at its Unicode offsets. The runner compares every blended list with an independent implementation of the interleaving rule and stops on any mismatch. The digest covers ordered positions without publishing the individual predictions.

## 中文摘要

这组验证以找全原文区间为准。当前问题单独搜全库时，前五条结果在 3,269 轮里找全了 1,157 轮。把上一轮检索首项当成唯一资料，降至 642 轮。兼顾上轮来源和全库，增加至 1,289 轮。若用户明确要求只查所选资料，仍应保持限定。只有用户允许检索其他资料时才可选择扩展模式。

最后两行假设已从人工标注得知上一轮资料，不能当成自动选中率。评测没有对生成的答案打分。
