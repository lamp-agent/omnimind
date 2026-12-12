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
* `grounded` indicates passage support under the checks below. It cannot certify
  truth, recover a missing transcript or prove semantic entailment. A user
  should still inspect the underlying sources when a decision matters.

## How selection works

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

To compare modes with your own data, record the question, expected evidence
IDs and expected refusal for missing information. Compare both recall and
citation precision. Adding more context can introduce unrelated documents.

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
| `OMNIMIND_ANSWER_HOPS` | `1` for direct search or `2` for graph expansion. |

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

音视频问答依赖可用的转写、OCR 或画面描述。没有可读文本时仍可通过媒体检索找到
原件。可选的聊天模型会接收问题和经过筛选的文字证据，启用前请核实模型服务的数据
使用权限。程序会验证引用与原文是否一致，语义、数值含义和事实仍需结合原件核实。
