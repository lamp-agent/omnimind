# 故障码与手册版本 · Fault codes and manual revisions

同样是 E17，系统需要区分 E170 和 E17-2，还要排除其他型号和固件的处理办法。这里用 60 道合成工单检查两件事。能否找齐所有适用条目，并且只返回适用条目？按原文核对“处理办法”时，能否识别字段缺失和来源冲突？

在仓库根目录按[安装说明](../README.zh-CN.md)准备好 Python 环境，运行以下命令。程序只用本机 CPU，在临时目录创建资料库，完成后清理。省略 `--output` 会直接输出汇总结果。想先看一条工单的处理过程，可以运行[售后演示](support-demo.md)。

From an installed checkout, run the following command. Omit `--output` to print the summary. The runner creates a temporary catalog, uses the local CPU encoder and removes the catalog on exit.

~~~sh
python -m benchmarks.support --output work/support.json
~~~

## 如何读结果 · Results

[查看完整报告及 P50、P95 检索耗时 · JSON report with retrieval timings](../benchmarks/results/support.json)

| 条件 / Task | 方法 / Method | 首条正确 / Top 1 | 找齐 / All found | 找齐且无多余 / Exact set | 无匹配条目时返回空 / Correct empty |
| --- | --- | ---: | ---: | ---: | ---: |
| 仅故障码 / Code only | lexical | 8/9 | 7/9 | 7/9 | 1/3 |
| | hybrid | 9/9 | 7/9 | 7/9 | 0/3 |
| | lookup | 9/9 | 9/9 | 9/9 | 3/3 |
| 故障码、型号和固件 / Code with tags | lexical | 32/33 | 33/33 | 23/33 | 7/15 |
| | hybrid | 33/33 | 33/33 | 16/33 | 3/15 |
| | lookup | 33/33 | 33/33 | 33/33 | 15/15 |
| 同一批题，故意不传标签 / Omitted tags | lookup_without_tags | 9/33 | 33/33 | 1/33 | 12/15 |

带标签时三种方法都找齐了 33 道有匹配条目的题所需的证据，差异在于是否混入其他条目。前两种方法提前按相同标签限定检索范围，精确查找在查询时应用标签。最后一行单独检查省略型号和固件的影响。没有标签时，完整故障码仍会匹配多个产品。

对照标准证据逐条核对，33 道题的状态、字段值、引文位置和缺失记录均正确。其中 4 道符合预期，8 道不符，5 道未给预期且字段一致，8 道存在冲突，8 道缺少字段。将实际检索和核对串起来，连同 15 道应返回空的题，共通过 48 道。另有 8 条旧版证据仍能回看。混入旧版、其他集合或其他租户的证据时，10 次核对都被拒绝。

这批手册是专门构造的短文本，每道题都已给出故障码。结果只描述这批输入，无法推断真实工单、自然语言提问、图片或音视频的表现。

## Protocol v1

The manuals and tickets are synthetic. This run measures short text records with a
known identifier. It does not estimate success rates for real support tickets or media.

The generator uses seed 20261226 and a SHA-256 ordering. The frozen manifest includes
the insertion order, original text, collections, tenants, tags, lookup inputs, reference
sets, expected field values and statuses. The runner verifies its digest before creating
a temporary catalog. Titles and filenames contain no answer labels. Search requests contain only the query and its scope.

Manifest SHA-256
`7332e9021939aee2fb469949c3107932a15bb3c182f6d764143c53f64f3ec1fe`.

- Cross two models (`M1`, `M2`) with two firmware tags (`v1`, `v2`). Each pair has
  entries for `E17`, `E170`, `AE17`, `E17-2`, `B-42`, `Z4.A`, `FX/311` and `A_21`.
  Each code has one conflicting second entry across the four pairs. One additional
  code applies to just one pair. Three queries have no exact entry anywhere.
- Publish eight earlier revisions before importing the current cards. Keep one card in
  a separate collection and another under a separate tenant. All cards fit in one chunk.
  The model and firmware tags describe applicability. The catalog version counts
  successive publications of a single source. They serve different purposes.
- **Code only** uses 12 questions and accepts all current public entries for a code.
  **Code with tags** uses the same 12 questions for each of the four model and firmware
  pairs, for 48 questions. Only the applicable entries are relevant. Keep results for the
  two tasks separate. No query requires more than five entries.
- In each task run lexical search, hybrid search with the local CPU encoder, and code
  lookup. Each receives the same code, read grant, collection and five-result limit.
  For the tagged task give both search baselines a read scope restricted to the exact
  same tagged revisions, computed from catalog metadata before timing. Lookup applies
  the requested tags during retrieval. An additional control runs lookup without tags
  against the tagged task's labels to isolate the effect of omitting applicability.
- For questions with references, count a first hit, coverage of all references, and
  exact agreement with the complete reference set. For questions without references,
  count empty results separately. Count irrelevant hits across all questions.
- Review the 33 nonempty tagged reference sets independently of ranking. Test agreement,
  expected value matches and mismatches, missing fields, and conflicting values. Count
  correct statuses separately from checks that also have the right field values,
  citations and missing IDs. Measure end-to-end success using the tagged lookup results
  as well. A correct empty lookup counts only on a genuinely empty reference set.
- Verify that a previously authorized reader can still open a retired citation while
  review rejects it. A mixed selection including an out-of-scope reference must fail as
  a whole. Reject any search response outside the permitted current revisions.
- Time only the in-process retrieval calls using a monotonic clock. Use a warm-up pass
  and three measured passes, rotating method order across queries and passes. Report
  the median and nearest-rank 95th percentile in milliseconds. Exclude catalog setup,
  request construction, field review and scoring. No HTTP, OCR or model service is
  involved. Compare only within a task on the same host. These small local timings
  cannot predict latency on a large catalog.

## Report fields

`top1_hits`, `covered_all` and `exact_set` use `positives` as the denominator. A complete
result with extra entries increases `covered_all` and leaves `exact_set` unchanged.
`negative_empty` uses `negatives`. `irrelevant` counts individual entries among all
`returned` hits. Each task and method has its own `latency` summary over measured calls.
The runner checks that each pass returns the same ordered IDs, then scores each query once.

`field_review_on_reference_sets` groups the 33 nonempty tagged queries by expected
status. `status_correct` checks only the decision. `fully_correct` also requires exact
values, evidence IDs, source revisions, excerpts, character offsets and missing IDs.
Since 0.12.1 this check also verifies the identifier and its offsets on the same unchanged inputs.
`lookup_and_review_correct` counts all 48 tagged queries, including the 15 that must
return no evidence. `revision_and_scope` covers the eight retired entries and two
entries outside the reader's grant. The run stops if a scope or revision check fails.
