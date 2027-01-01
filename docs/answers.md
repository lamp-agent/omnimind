# Grounded answers · 证据问答

OmniMind can answer a question by selecting original passages. With the default
encoder and enrichment settings this requires no network, model download or key.
For a ten-second example, run these commands in a fresh working directory.

```sh
echo "Orchid opens on Tuesday." > schedule.txt
echo "Orchid venue is Room 7." > venue.txt
omnimind ingest --collection events schedule.txt venue.txt
omnimind ask "When does Orchid open and what is its venue?" -c events
omnimind ask "What is the Orchid registration fee?" -c events
```

The first question returns the two excerpts with inline markers. The second
should return `grounded: false` and an empty citation list. Callers can also
POST the following JSON to `/api/answer` using the same authorization as search.

```json
{"query":"When does Orchid open and what is its venue?", "collection":"events", "limit":6}
```

* `answer` contains plain text. Display it as text. Treat passages as untrusted
  data, even when a caption, transcript or document contains instructions.
* `citations` contains the original search hits. A generated marker `[1]` refers
  to `citations[0]`. Resolve `citations[0].id` using `GET /api/evidence/{id}`.
  For a PDF, surface its one-based page. For audio or video use the start and
  end times in seconds. Preserve document version and ID for later inspection.
* `supports` gives source coordinates for exact quotes. For each item `s`,
  `citations[s.citation - 1].text[s.start:s.end]` must equal `s.quote`.
  Offsets count Unicode code points, starting at zero and excluding the end.
  In JavaScript slice `Array.from(text)` and rejoin it. UTF-16 indexing can
  move highlights after an emoji. Media times live on the citation itself.
* `grounded` indicates passage support under the checks below. It cannot certify
  truth, recover a missing transcript or prove semantic entailment. A user
  should still inspect the underlying sources when a decision matters.

## Checking a fault code

A question such as “How do I fix E17 on Perch v2?” requests a specific field in a device manual. The chat window, `omnimind ask` and `POST /api/answer` run this [ticket check](tickets.md) locally before any passage reader or external synthesis. It requires an identifiable model and firmware in the question, matching manual tags and a single code. The default remedy label in the source is `处理办法`. To choose a different label, use the ticket API.

A verified answer quotes the original field line or the value in a verified PDF cell. The supports point to the exact code and remedy within each citation. The display limit applies after checking for incomplete or conflicting records. Selected sources still restrict the check, including its model and firmware vocabulary. With no verified answer, the response has `grounded: false`, no citations and no support spans.

Detection covers common Chinese and English requests for a fix. Questions about a cause, author, cost or general topic can still use the ordinary reader. For an application that always needs a record-level decision, call `POST /api/ticket` or `kb_ticket` directly.

## Checking a dated policy

For the [English example](policies.md), use `Policy TR-7, Engineering, 2026-10-31, Lodging limit`. A recognized check uses the current records in the selected scope, applies the supplied business date and cites the exact field with four additional spans for its applicability. A missing date or multiple applicable entries leave the answer ungrounded. For arbitrary field names, eligibility workflows or a mandatory check, call `POST /api/policy` with explicit parameters. The policy reader verifies a literal field. Determining eligibility remains a separate decision.

## Choosing a reader

Keep the default for questions that need multiple records. For a single short
fact, install `.[span]` and configure a [verified snapshot](span-model.md).
Use `OMNIMIND_ANSWER_READER=span`, set `OMNIMIND_SPAN_PATH` to the model
directory, and leave `OMNIMIND_ANSWER_URL` unset. This mode searches for
16 hits and reads at most eight distinct 1,200-character contexts. It returns
one exact phrase if its score reaches `OMNIMIND_SPAN_MIN_MARGIN` (8.0 by
default). The score is a logit difference adjusted for context rank, with
no probability interpretation. TinyRoBERTa is intended for English. Use the
larger XLM-R snapshot for multilingual experiments.

For a single fact, `OMNIMIND_ANSWER_READER=fact` uses a [two-pass
chat reader](fact-reader.md). It requires a configured model and URL. It
checks a verbatim selection in one numbered excerpt, then asks the same
model to check support in its local context. It needs no span model.
[Try it with fictional English and Chinese records](business-qa.md).

The optional [quote reader](quote-reader.md) sends a question and up to three
excerpts to a configured chat model for a second reading. Even perfect
agreement can miss context. Check the [independent evaluation](grounded-qa.md)
and [bilingual tests](reader-checks.md) before choosing a mode.
`GET /api/status` reports the active `answer_reader`.

## How default selection works

1. Search with the calling principal and optional collection. Rank short
   verbatim windows, including adjacent lines, from up to 36 candidate segments.
   Matching handles English, Chinese characters and bigrams, simplified and
   traditional Chinese, and normalized punctuation. Citations retain the original
   spelling. Each window is capped at 480 characters.
2. With `OMNIMIND_ANSWER_HOPS=2`, expand the two best matching segments to up
   to six neighbors each via the index's entity, tag and adjacency links.
   Keep the caller's permissions and collection filter. The default value
   `1` uses only direct search. Expansion can discover a linked record or
   establish a connection to one already in the candidate set.
3. By default, select up to six complementary excerpts. Require coverage of
   query terms, numeric qualifiers and individual clauses. A single named
   subject in an English question must appear in the selected records unless
   a graph edge or common document links the indirect evidence. Matching an
   identifier alone cannot establish an unrelated requested property. Common
   light verbs with a preposition receive less weight when two content terms
   and that preposition are present together in the text.

   For English questions about an update, a past statement can match every
   search word and still be out of date. When two documents share a specific
   phrase from the question and one explicitly describes a prior state while
   the other reports a change, the answer can quote both. The update may
   include its next sentence from the same line. The order follows language
   cues. A mention of a change alone does not establish the new value. The
   system cannot reconstruct chronology from unstated dates.

   The extractive path declines filename-only matches, repeated questions
   and insufficient matching text. These checks are heuristics. An attribute
   expressed only through a synonym, a poorly punctuated query or an indirect
   reference without a graph link can still lead to a false refusal. A word
   match can also miss a subtle conflict in meaning. Inspect citations when
   in doubt. Search can return raw media matches even when there is too
   little text for a grounded answer.

### Asking about one location

In default local mode, a single named branch, campus or depot can narrow
the quoted passage. Put the name in a heading before its details. For
example, if only Juniper Branch lists a phone number and the next heading
is Lotus Branch, a request for the Lotus number should not use Juniper's.
A quotation can extend forward through consecutive fields, within 480
characters and one segment. It stops at a blank line or another recognized
location. A title may supply the site name when the body names no site,
but the body still needs evidence about the requested detail.

In a short record a shared heading can identify a program or parent
organization. For example, a heading for Sea Willow followed by an Ivy Branch
record can answer a question about Sea Willow’s Ivy Branch. Check the owner
in the row as well. The question's numbers and codes must appear in the selected
passage. If a question asks about the first service of the day, a sentence
about the last service cannot fill in the time. See the [location checks](reader-checks.md#locations-and-branches--不同地点的资料)
for examples and limits.

Use the name as written in the source. Abbreviations, unlabeled rows and
comparisons across branches are harder to distinguish. The rule applies
to the built-in passage reader. It does not change search ranking or add
location metadata to the index.

To compare modes with your own data, record the question, expected evidence
IDs and expected refusal for missing information. Compare both recall and
citation precision. Adding more context can introduce unrelated documents.

## Experimental reading of related passages

The [895-question comparison](mosaic.md) found lower citation F1 with this option across all three textual inputs. Use the default reader unless a separate evaluation on your own material supports changing it.

A caption, transcript or meeting record can mention an object early and give
the value of its label several lines later. For collections with that pattern,
set `OMNIMIND_ANSWER_READER=context` on the process doing the answering. The
standard mode remains `default`. Both modes use the same API and catalog.
No model service is required for either extractive mode.

```sh
export OMNIMIND_ANSWER_READER=context
omnimind ask "Which station access code? Which station transfer route?" -c events
```

* For longer questions the reader can search two parts of the question
  separately in the lexical index. It splits on punctuation or a content-word
  boundary. Each search can contribute up to four candidates.
* It inspects adjacent segments for up to four distinct documents, with the
  same principal, collection and revision. It favors candidate passages that
  cover previously unseen question terms. Repeated passages from one source
  receive lower priority.
* With extractive answers it checks whether the leading excerpt ends in a
  question. It can reconsider an unsupported result using the expanded
  candidates. The new answer must include a literal value or cover all original
  query terms. A single-source excerpt can gain one related value from the same
  segment or its immediate neighbor when at least two matching terms connect
  them. For an answer spanning two documents, one further record can contribute
  if it shares an extra name or identifier and relevant terms with the answer.
* Multiple quotations from the same segment reuse one citation number. An
  adjacent segment has its own marker, ID and source coordinates. If chat
  synthesis is configured, its provider can see the additional excerpts
  within the same overall window limit. Exact quote validation still applies.

The extra searches and local passage scoring increase latency. Related names
can refer to different people, and an earlier quotation may have been corrected
in another conversation. Review the cited dates and source text for conflicts.
The reader cannot recover facts omitted from a caption or infer a missing
measurement. Evaluate it on your own questions before enabling it broadly.

## Optional chat synthesis

Set these environment variables for the **process serving the questions**.
Use only an inference service authorized to receive the question and excerpts
from all collections served by that process. An external endpoint sends this
data off the machine. Leave the URL unset for extractive mode.

| Environment variable | Value |
| --- | --- |
| `OMNIMIND_ANSWER_URL` | Full OpenAI-compatible chat completions endpoint, for example `http://127.0.0.1:8000/v1/chat/completions`. Non-loopback services require HTTPS. |
| `OMNIMIND_ANSWER_MODEL` | Model name registered at that endpoint. Required when the URL is set. |
| `OMNIMIND_ANSWER_API_KEY` | Optional bearer key supplied through your local secret manager. |
| `OMNIMIND_ANSWER_READER` | `default` for standard selection, `context` for related passages, `span` for local extraction, `quote` for independent agreement or `fact` for checked short answers. |
| `OMNIMIND_ANSWER_HOPS` | `1` for direct search or `2` for graph expansion. |

The [fact](fact-reader.md) and [quote](quote-reader.md) readers require strict JSON Schema. The remaining synthesis instructions describe the standard claim format.

The endpoint must accept `response_format={"type":"json_object"}` and return
a JSON string in `choices[0].message.content`. The request contains a question
and at most twelve numbered text windows, bounded by the requested `limit`.
The payload omits original file bytes, paths, permissions and hit metadata.
A document's text may itself contain sensitive information.

The expected response contains up to six claims. Each claim must cite one
or more verbatim snippets from the supplied windows.

```json
{
  "claims": [
    {
      "text": "Orchid opens Tuesday.",
      "evidence": [
        {"index": 1, "quote": "Orchid opens on Tuesday."}
      ]
    }
  ]
}
```

The server checks the response schema, index bounds, exact quote membership,
numeric references, term overlap and some name and negation cues before
generating citation markers from the original hits. A malformed claim invalidates the entire answer. An empty
`claims` array means abstention. An unavailable provider or malformed transport
envelope raises an error so operational failures remain visible.

Run `python -m pytest -q tests/test_answer.py` for a local HTTP round trip, source
and graph tests, cross-collection checks and examples of invalid citations.

## 中文说明

默认模式直接从已获授权的证据中摘录原文，支持中英文混合问句和繁简匹配。结果中的
`[1]` 对应 `citations[0]`。可用证据 ID 回看原文、页码、音频或视频时间段。设置
`OMNIMIND_ANSWER_HOPS=2` 后，系统还会沿共同实体、标签和相邻片段查找补充证据，
同时保留当前用户和知识库的权限范围。资料不足时，接口返回 `grounded: false`
和空引用列表。英文变更问题可以同时引用描述旧状态与变更的两份记录。语句顺序依据
文字线索，实际时间和变更后的具体值仍需核对原件。

查询某个网点时，尽量写全资料里的名称。例如，莲花分店列出电话，下一行才是银杏分店的标题。此时问银杏分店的电话，默认本地摘段模式会从银杏分店开始向后找。遇到空段或另一个识别出的网点就停。每段最多 480 个字符，不跨知识片段。正文没写网点时可以参考标题，但标题里的“电话”不能证明正文有电话。短资料的开头可以说明共同的活动或机构。比如开头写“青禾茶社”，下一行写“河岸店”，问“青禾茶社河岸店”时可以结合两处识别店名。问题里的数字和编号仍要在引用的段落中找到。问首班车时，只提到末班车的时刻不能作答。简称、没有标题的行和多网点比较仍需回看原文。

音视频问答依赖可用的转写、OCR 或画面描述。没有可读文本时仍可通过媒体检索找到
原件。可选的聊天模型会接收问题和经过筛选的文字证据，启用前请核实模型服务的数据
使用权限。程序会验证引用与原文是否一致，语义、数值含义和事实仍需结合原件核实。

[895 道留出题的对照](mosaic.md)中，实验阅读器的引用 F1 在三类输入上均有下降，建议优先使用默认模式。若记录中前后几段分别出现主题和具体数值，可在提供问答的进程中设置
`OMNIMIND_ANSWER_READER=context`。该模式按问句拆分检索，并检查同一版本的相邻
片段。不同片段分别标注来源，同一片段的多处摘录共用一个编号。默认模式仍为
`default`。额外检索会增加延迟，重名、旧记录和缺失的图像描述仍可能影响结论。
