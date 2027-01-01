# Independent bilingual reader checks · 双语业务问答验收

The [frozen fixture](../benchmarks/reader_cases.json) contains 64 hand-written
questions and 56 fictional business records. It tests whether a reader
finds an answer, binds it to the right source and declines a plausible
question when the records lack its answer. The two languages use different
scenarios and share one index. Each record competes with all the others.
Only the raw records, neutral titles and opaque record IDs enter the index.

Each language has 14 questions requiring one fact, 14 requiring abstention
and four requiring facts from two separate records. A table is a plain-text
record with delimited rows. The suite does not test document parsing, visual
recognition or the ability to translate between languages.

## Protocol

The corpus, questions, accepted values and source mapping were frozen before
the first baseline run. The canonical JSON SHA-256 is
`36655091d5683e450b524ecbbf072cc206125e45e26b21f18769c0084b274f48`.
The [runner](../benchmarks/reader_checks.py) verifies that digest, builds
a temporary index with `local-v2` and uses ordinary `KnowledgeBase.answer`
calls with a citation limit of six. Enrichment, remote inference, graph
expansion and reranking are disabled. The short-answer threshold was set on
a separate development set. No threshold search uses these questions.

The reported counts have separate denominators.

* **Supported** requires the accepted value in an exact quotation from its
  designated record. The runner checks the returned segment text against the
  index, the start and end offsets, the citation index and the visible marker.
  Broken bindings stop the evaluation. Matching uses Unicode NFKC, case
  folding and whitespace normalization, with ASCII letter and digit boundaries.
* **Only expected sources** also requires the returned record set to match the
  expected set. A complete quote can contain both a correct value and other
  content. This measure alone cannot show which value a person would choose.
* **Exact short answer** requires a supported single answer whose entire
  text matches an accepted value after removing markers and terminal punctuation.
  The default reader typically returns sentences and is disadvantaged here.
* **Correct refusal** requires `grounded=false` with empty citations and
  supports. Cases include look-alike entities, other years or locations,
  explicit negatives, missing table cells, false premises and unrelated requests.
* **Two records** requires a separate matching quotation from each designated
  source. A single quotation containing both values cannot pass. The report
  counts partial answers separately and never credits them as complete.
* **Sources at 8** checks ordinary search before answering. It does not
  measure whether the reader considered the right part of a long record.

## Baseline

Ordinary hybrid search returned all required documents in its first eight
hits for every answerable question. The [default reader](../benchmarks/results/reader-default.json)
returned supported quotations on 15 of 28 single-fact questions and both
facts on all eight cross-record questions. It correctly declined 22 of 28
questions with missing evidence. The four location substitutions all led
to incorrect answers. A matching branch or campus name matters even when
the remaining question matches an existing record closely.

## Frozen reader comparison

Both local span readers used INT8 ONNX snapshots on CPU, two intra-op threads
and a frozen minimum adjusted margin of 8.0. Runs used the same 56 documents
and the same answer and citation checks.

| Language | Reader | Supported /14 | Only expected sources /14 | Exact short /14 | Correct refusals /14 | Both records /4 | Partial only /4 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| English | Default | 8 | 8 | 0 | 11 | 4 | 0 |
| English | [TinyRoBERTa](../benchmarks/results/reader-tinyroberta.json) | 8 | 8 | 7 | 13 | 0 | 4 |
| English | [XLM-R](../benchmarks/results/reader-xlmr.json) | 9 | 9 | 7 | 10 | 0 | 4 |
| Chinese | Default | 7 | 6 | 0 | 11 | 4 | 0 |
| Chinese | XLM-R | 11 | 11 | 10 | 9 | 0 | 3 |

On English questions TinyRoBERTa produced seven exact short answers. It missed
both single-record table lookups. On all four two-record questions, its one
answer span contained only part of the requested information.

Across both languages, XLM-R increased single-fact support from 15 to 20
out of 28. It also made nine unsupported responses on missing-information
questions, compared with six for the default reader. XLM-R missed all four
table lookups and produced only partial answers on seven two-record questions.
It abstained on the eighth. A reader returning one span from one document
cannot satisfy a request that requires two separately cited sources.

Use the default reader for questions spanning multiple records. For a single
field where brevity matters, the span readers merit a trial against your own
records. Include missing information and similar branch names in that trial.
These small synthetic counts do not establish production accuracy.

### Out-of-scope language diagnostic

TinyRoBERTa declined all 32 Chinese questions. This includes all 14 missing
answers but also every answerable question. Its Chinese refusal count would
make a combined refusal metric misleading.

## Locations and branches · 不同地点的资料

The [sites panel](../benchmarks/fixtures/sites.json) adds 16 fictional records to a separate, fresh index. Its 32 questions split evenly between English and Chinese. Each language has eight single facts and eight questions with insufficient evidence. A similar service at another location, or a date or identifier shared by two locations, can look convincing even when the requested detail is absent. The [runner](../benchmarks/reader_checks.py) uses the same passage and citation checks described above. No extra hints or collection filters identify the intended location.

~~~sh
python -m benchmarks.reader_checks --panel sites --output work/reader-sites.json
~~~

这组题单独建库，共 16 份虚构资料。中英文各 16 问，每种语言一半有答案，一半缺少必要信息。只用普通问题和原文进行检索。若某项规定只出现在另一处网点，引用那里的原文仍然算误答。有答案时分别统计能找到来源、有原文支持、只引用指定来源和误拒答。短答还必须与目标值一致。分组看这几项，能分辨哪里缺资料、哪里串用了别处的资料。

## Reproduction

From a developer checkout, run each command in its own process. The report
path must be new. The standard reader requires no model weights. See
[local model setup](span-model.md) for the optional, pinned CPU snapshots.

```sh
python -m benchmarks.reader_checks --reader default --output default.json
export OMNIMIND_SPAN_MIN_MARGIN=8.0
python -m benchmarks.reader_checks --reader span --model models/tinyroberta-squad2 --output tiny.json
python -m benchmarks.reader_checks --reader span --model models/xlmr-squad2 --output xlmr.json
python -m pytest -q tests/test_reader_checks.py
```

The JSON files include counts by language and scenario. The combined counts
are mechanical sums. Keep the English-oriented TinyRoBERTa Chinese run
separate as an out-of-scope diagnostic. Wall time includes the first model
load and answer-time searches, excluding indexing and the separate retrieval
probe. It depends on machine load.

## 中文说明

验收集含 56 份虚构业务资料，所有资料进入同一个干扰库。中英文各 32 题，
其中单事实 14 题、应拒答 14 题、跨记录双事实 4 题。只有答复中的原文片段、
引用编号、来源和字符位置都对应，且片段包含预先指定的目标值，才算有据命中。
跨记录题必须分别引用两份资料，答出其中一个事实只记为部分命中。

XLM-R 的单事实有据命中为 20/28，默认模式为 15/28。但缺失信息时，XLM-R 正确拒答
19/28，默认模式为 22/28。双事实题默认模式 8/8，XLM-R 为 0/8，其中 7 题只命中
一个事实。短答案模式一次只能返回一段原文。多文档问题建议保留默认模式。

这套小型用例适合检查错误类型。它不代表真实业务分布，也无法证明通用问答能力。
短答案匹配与整段证据命中分别统计。TinyRoBERTa 的中文结果只用于观察超出
预期语言范围时的行为。它对 32 道中文问题全部拒答。
