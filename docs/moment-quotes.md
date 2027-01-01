# Timed quotations · 音视频原话定位

[中文说明](#音视频原话定位) · [Moment retrieval](moment.md) · [Speech transcription](enrich.md) · [Media review](perception.md)

## Find the line

A technician remembers hearing “check the inlet” during a training video. Use `quotes` to locate those words in timed transcripts and subtitles. Choose `moments` for a description such as “the technician opens a valve, then a light turns green”.

```sh
omnimind quotes "check the inlet" -c training --channel speech -n 5
omnimind quotes "check the inlet" --evidence-id EVIDENCE_ID
```

Send the same request to `POST /api/search/quotes` with your normal library credentials.

```json
{
  "phrase": "check the inlet",
  "channel": "speech",
  "collection": "training",
  "limit": 5
}
```

`phrase` accepts 2–160 printable characters on a single line. Use `speech`, `subtitle` or `any` (default). Select a collection and up to eight `required_tags` to narrow the search. Each result must have all requested tags. To inspect known segments directly, pass one to six distinct `evidence_ids`. All must be available and within the requested scope. The result limit is 1–20, with a default of five.

A `located` result reports each matched `quote`, `channel`, `evidence_id` and its absolute `start` and `end` in seconds. Check `precision` before using the offsets.

| Precision | Time bounds |
| --- | --- |
| `word` | First to last matching ASR word, with complete ordered alignment for that utterance |
| `utterance` | The entire recognized phrase or sentence when word alignment is incomplete |
| `cue` | An embedded or standalone subtitle's display interval |

If a subtitle spans a cut, each returned part stays within its own evidence window and has `clipped: true`. Inspect adjacent parts to recover the complete interval. A standalone subtitle file has its own timeline and no automatic link to a video.

The default `match` value, `literal`, ignores ASCII case and collapses whitespace. It preserves punctuation and accepts `E17` in `故障E17` while rejecting `X-E17`, `E170` and `E17.2`. A match must fit inside one timed entry. The lookup never treats a title, OCR text or image description as spoken words.

### Find a subtitle by its voice label

In this [short meeting transcript](../examples/meeting/briefing.vtt), two people discuss a deadline in the same interval. Search for a phrase and the full name given in the captions.

~~~sh
omnimind ingest examples/meeting/briefing.vtt -c meetings
omnimind quotes "send the draft" --voice "Lin Chen" -c meetings
~~~

The hit quotes “send the draft” at 5–8 seconds. The line attributed to Alex at 9–12 seconds also contains these words. Omit `--voice` to see both. The same filter works in the workspace and in `POST /api/search/quotes` or the MCP tool `kb_quotes`. For a [LampOS Agent](../integrations/lampos/README.md#check-a-line-from-a-meeting), explicitly grant `omnimind_quotes`.

~~~json
{"phrase":"send the draft","voice":"Lin Chen","collection":"meetings"}
~~~

A hit can include a `voice` from the source's [WebVTT voice span](https://www.w3.org/TR/webvtt1/#webvtt-cue-voice-span). Check the full cue. The label describes the caption author's attribution. It cannot establish someone's identity or their agreement with a proposal. Multiple people in one cue share its time range. A video cut may clip that range.

- Use a complete, case-sensitive label of 1–80 printable characters without surrounding spaces. Runs of ordinary spaces count as one. Use `any` or `subtitle` for `channel`. The label filter excludes unlabeled cues and speech transcripts.
- Import a `.vtt` file or media with a selected WebVTT track. Use a single outer `<v Name>` span or separate, explicitly closed spans. Ambiguous attributions are omitted. Plain text names and SRT prefixes do not supply labels.
- For existing libraries, upload the same file with the same source and collection, or preview and publish the original [folder sync](folder-sync.md). On the first import under this parser version, WebVTT files and recordings with indexed subtitles get a new revision, even if the bytes are identical. This includes recordings with other subtitle formats. The new parser reads the labels provided by WebVTT. It cannot add missing names. Older citations still open the earlier text. Further imports reuse the revision if nothing else changes.

### Search across Chinese scripts

For a continuous phrase of 4 to 160 Han characters, select **Simplified & traditional** in the workspace or set `match` to `han` in the HTTP or MCP request.

~~~sh
omnimind quotes "核对绿色标签" --match han -c training
~~~

A match can have `"quote":"核對綠色標籤"` and `"normalized":true`. Verbatim hits have `normalized` set to false. The times come from the original row or its aligned words. The comparison uses OpenCC traditional-to-simplified conversion on contiguous Han text. A conversion must preserve the length and match both in context and on the original substring. It keeps separators, digits, extra characters and line breaks as boundaries. Use `literal` for mixed text.

Different characters sometimes share a simplified form. A matched phrase can occur inside a longer instruction, including a warning against the action. Read the whole entry and replay the source before using it as evidence. See the [Mandarin recording experiment](mandarin.md).

### Allow a comma between English words

A speaker pauses after “check” and the transcript reads “check, the inlet”. The following request can find the line even when the search phrase omits the comma.

```json
{
  "phrase": "check the inlet",
  "match": "words",
  "channel": "speech",
  "collection": "training"
}
```

In `words` mode, `quote` still contains the original `check, the inlet`. The result carries `normalized: true` when the comma rule was needed and `normalized: false` for a literal match. Both the quote and the timestamps come from the original text and its timings.

The extra rule works only for runs of lowercase English words, each at least two letters long except the article `a`. It accepts a space or tab between words, optionally preceded by one comma (`,` or `，`). It never adds or skips a word. It preserves case when applying this extra rule and leaves numbers, contractions, dotted abbreviations, uppercase acronyms and hyphenated codes to literal matching. The rule also skips entries with common English negations such as “no”, “not” and “never”.

For speech, an extra match needs complete word alignment for the utterance, with a separate timestamp for each matched word. The `words` search always stays on one line. It skips repeated matches in a cue or utterance when separate timings cannot distinguish them. For multiline subtitles, use the default `literal` mode.

An `insufficient` result means the search found no matching timed text. Speech requires [ASR during ingestion](enrich.md). Transcription errors, missing subtitles, differences in punctuation and phrases split across entries can all hide genuine speech. A lookup without explicit IDs checks the first 1,024 indexed text candidates in catalog order. A true `truncated` flag means that more hits or unchecked candidates remain. Narrow the collection, add tags or check known IDs.

## Check the original recording

To verify what a speaker said while a light changed color, select the video evidence ID from a hit. [Configure a reviewer](perception.md) with both image and audio input. Review transmits samples from the selected evidence windows to that reviewer. Quote lookup alone runs locally without a model call.

```sh
omnimind review EVIDENCE_ID --question "What do you hear and what color is the light?" --require-channel audio --require-channel frame
```

For `POST /api/review`, supply the same evidence ID and the required observation kinds.

```json
{
  "evidence_ids": ["EVIDENCE_ID"],
  "question": "What do you hear and what color is the light?",
  "require_channels": ["audio", "frame"]
}
```

Use `audio` for a sound sample, `frame` for a video image, `image` for a still and `pdf` for a rendered page. Each selected item must supply every required kind before the model is called. Its citations must also cover each kind across the returned observations for that item. Missing support yields no observation. Omit `require_channels` to keep the usual review behavior.

Review samples the selected segment, which may be longer than the matched line. Citations identify the samples used. They cannot certify that the words and light change were simultaneous or that an observation was interpreted correctly. Inspect the original around the reported offsets for that level of detail.

## Evaluation protocol v1

`python -m benchmarks.moment_quotes` uses four generated four-second Matroska clips. Each clip contains two shots, one cut at 2.0 seconds and three embedded SRT cues. Cues occupy 0.35–0.95, 1.40–2.40 and 2.80–3.60 seconds. The second cue spans the picture change. The 12 literal probes and 12 near misses include altered codes, mixed scripts and reordered words. No speech model is involved.

The optional speech experiment uses the 73-recording [English speech diagnostic](enrich.md). Run `python -m benchmarks.moment_quotes --speech-corpus validation.parquet --model PATH` with DuckDB, the speech dependencies and a local Whisper model. It selects up to four middle words from each normalized human reference. For each probe, replace the last word with the last word of the next eligible recording in cyclic order. Keep the first changed phrase absent from every normalized reference. The resulting 73 negatives test missing quotations against reference transcripts. There are no independent word-level time labels. Report the count and duration of word-aligned results without treating them as validated timings.

Both runs check their question and corpus manifest hashes before ingestion. The library is temporary. No input files or query text are included in the aggregate JSON. Choose a fresh filename with `--output`. Each question runs through lexical search, default literal lookup (`quote`) and the optional comma rule (`words`), with up to five results per method. Check recording identity at ranks 1 and 5, other-source contamination on positives, empty results on negatives, truncation and the median duration of a correct first result. For embedded subtitles only, count complete interval matches. All returned bounds together must cover the exact original cue without gaps or other sources, within a tolerance of two milliseconds. A search hit is a candidate, so a nonempty lexical response does not mean the engine answered a question.

The `words` report separately counts correct first results that needed the comma rule, positives with any extra match from another recording and negatives with any extra match. Compare the total hit and empty counts as well. Some literal hits may drop out of `words` mode under the single-line and timing rules. The initial lexical and literal results on the English recordings were known when the comma rule was designed.

### Embedded subtitle results

[Report from the four generated clips](../benchmarks/results/moment/quotes-subtitles.json)

| Method | Correct source first | Full cue with correct source | Missing line returned empty | Median first correct span |
| --- | ---: | ---: | ---: | ---: |
| Lexical search | 12/12 | 0/12 | 0/12 | 2.0 s |
| Literal quote | 12/12 | 12/12 | 12/12 | 0.6 s |
| Words | 12/12 | 12/12 | 12/12 | 0.6 s |

All three methods found the video first on every positive. No subtitle probe required the extra comma rule. The difference here comes from using explicit cue timing and requiring the entire line to match. These generated clips test subtitle handling, including cuts. They do not measure recognition of real speech.

### English speech results

The same 73 recordings were indexed twice on CPU, once with [Whisper Tiny](../benchmarks/results/moment/quotes-speech-tiny.json) and once with [Whisper Small](../benchmarks/results/moment/quotes-speech-small.json). Both sets use the same 73 positive probes and 73 near misses.

| Model | Method | Source first | Source in first five | Empty on negatives | Word timing on correct first hits | Median first correct span |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Tiny | Lexical | 66 | 70 | 1 | — | 4.4825 s |
| Tiny | Literal | 31 | 31 | 73 | 30/31 | 1.18 s |
| Tiny | Words | 34 | 34 | 73 | 33/34 | 1.18 s |
| Small | Lexical | 67 | 70 | 1 | — | 4.37 s |
| Small | Literal | 34 | 34 | 73 | 34/34 | 1.16 s |
| Small | Words | 37 | 37 | 73 | 37/37 | 1.20 s |

For both models, three first-place hits used the comma rule. No extra recording appeared among the quote hits in this panel. A strict lookup can miss genuine speech. Use keyword search to find candidate recordings when wording or transcription is uncertain. Listen to the source before citing it.

Use the [Tiny revision](enrich.md) or [Small revision](https://huggingface.co/Systran/faster-whisper-small/tree/536b0662742c02347bc0e980a01041f333bce120). The Small `model.bin` has SHA-256 `3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671`. Import older audio or video sources again with ASR enabled to add the new time alignment. Previously published evidence keeps its revision.

## 音视频原话定位

只记得培训视频里说过“检查进水口”，可以用 `omnimind quotes "检查进水口" -c training` 查字幕和带时间的转写。设为 `--channel speech` 只查语音转写，需在入库时启用语音识别。用 `--channel subtitle` 只查字幕。若只记得事件顺序，例如先打开阀门，再亮绿灯，可以用 [moments](moment.md) 找候选片段。

输入 `omnimind quotes "核对绿色标签" --match han` 可跨简繁查找。在工作台「逐字定位」下选择「简繁通查」，或在 HTTP 和 MCP 请求中加 `"match":"han"`。查询需包含 4 至 160 个连续汉字。遇到标点、数字或空格，请用原文匹配。结果里的 `quote` 始终保留原文，例如“核對綠色標籤”。字形有变化时 `normalized` 为真。时间来自原始转写或字幕，不会跨句拼接。

多个繁体字可能简化成同一个字。一段原话也可能出现在否定句中，例如“请勿启动设备”包含“启动设备”。请回听完整语句，再判断内容。参见[普通话录音评测](mandarin.md)。

英文转写里多了一个停顿逗号时，可在请求中加 `"match": "words"`。例如搜索 `check the inlet`，命中 `check, the inlet` 时，`quote` 保留原文，`normalized` 为真。逐字命中时该标志为假。默认的 `literal` 保留既有返回格式。

额外匹配只接受同一行内连续的小写英文单词，逗号后须有空格或制表符。含数字、缩写、连字符或常见英文否定词的表达不做这项放宽。语音还必须有完整、顺序一致的逐词时间，无法区分重复位置时会跳过该条。跨行字幕仍可用默认模式查找。

`located` 给出线索和相对原件起点的秒数。`word` 表示匹配词的估计时间，`utterance` 表示整段转写时间，`cue` 表示字幕显示时间。一条字幕可能跨越镜头切换，此时 `clipped` 会标出被切分的时间范围。独立字幕文件的时间轴需要自行与视频核对。

`insufficient` 只说明没有找到相符的定时文本。转写错误、漏字、标点不同或跨句都可能使原话无法匹配。若 `truncated` 为真，可以缩小范围或用 `--evidence-id` 指定片段。若需要同时核对声音和画面，给 `review` 同时指定 `--require-channel audio` 和 `--require-channel frame`。每个所选片段都要能提供两类样本，返回的引用也要覆盖两者。模型看到的是抽样内容，判断声画是否同步仍需在原件上复看。

在 4 个含内嵌字幕和镜头切换的合成视频上，三种方式均找对了 12 道正例的来源。两种原话定位都复原了全部 12 个字幕区间，对 12 个近似的无匹配短语都返回空结果。这组题没有用到逗号放宽规则。另一个实验使用 73 段有人工参考文本的英文语音，每条原句配一个替换末词的反例。语音参考仅能评估来源，没有独立的逐词时间标注。

在上述英文录音上，Small 的关键词检索有 67 次首位命中，但 73 个反例只有 1 次返回空结果。逐字查找时首位命中 34 次，允许词间逗号后为 37 次，两者均对 73 个反例留空。建议先用关键词找候选，再用逐字查找和原件回放确认引用。旧音视频可在启用语音识别后重新入库，以获得新的时间对齐信息。

### 按字幕署名查原话

[会议字幕](../examples/meeting/briefing.vtt)中，林岚问“周四能交海报吗？”，顾言答“周四能交海报初稿，终稿要等到周五。”两人共用第 1 至 4 秒的时间段。在工作台选“逐字定位”，搜索“周四能交海报”，再填入字幕上的姓名“顾言”。点开原文核对，周四交的是初稿。

~~~sh
omnimind ingest examples/meeting/briefing.vtt -c meetings
omnimind quotes "周四能交海报" --voice "顾言" -c meetings
~~~

使用 [LampOS Agent](../integrations/lampos/README.zh-CN.md#查一段会议原话) 时，需单独授权 `omnimind_quotes`。在 HTTP、MCP 和 LampOS 工具中，传入 `{"phrase":"周四能交海报","voice":"顾言","collection":"meetings"}`。姓名按字幕上的完整标注匹配，区分大小写。可用 1–80 个可打印字符，去掉首尾空格，内部连续空格视为一个。可以用默认的 `any` 或指定 `subtitle`，不能和只查转写的 `speech` 搭配。

只有新导入的 WebVTT 文件或读到的 WebVTT 内嵌字幕轨能提供署名。整段由同一人说时，可写 `<v 顾言>周四交初稿。`。多人共用一条字幕时，请分别用 `<v 姓名>…</v>` 包住每个人的话。时间仍以原字幕为准。署名取自文件，无法验证说话人的真实身份。未署名、归属不清或只有转写时，按姓名筛选会跳过这些内容。

旧库可以原地更新。手动导入的文件用原知识库和原来源再上传一次。[目录同步](folder-sync.md#同步本地文件夹)的文件请保留原目录和标签，先预演再同步。新版解析器首次处理旧库的 WebVTT 文件或已索引内嵌字幕的音视频时，即使字节相同也会发布新版本。其他格式的内嵌字幕也会重新解析，只有 WebVTT 原件中明确的署名才能用于筛选。旧引用仍能打开当时的文字。之后没有变化的文件会复用新版本。

## Finding a recording within a longer track

A keyword can lead to the correct file and still open the wrong part of the recording. [This diagnostic](../benchmarks/speech_timeline.py) joins the same 73 English recordings in their original order into nine tracks (8 × 8, then 9), with 750 ms of silence before, between and after clips. It locks the decoded audio, source intervals, track order and query list before transcription. The original samples occupy half-open intervals in a 16 kHz mono timeline.

Run this command once for each local model, using a new output path. Use the [speech data and dependencies](enrich.md) above.

```bash
python -m benchmarks.speech_timeline --speech-corpus validation.parquet --model PATH --output timeline.json
```

For each of the 73 positive probes the report checks whether a top result points to the correct track, whether the midpoint lies inside the source recording, and whether the entire returned interval stays inside it. It repeats this at ranks 1 and 5, and counts empty lists for the 73 missing phrases. Every returned citation is reopened as a separate read-only caller. The source intervals allow us to test which recording a player opens. They cannot certify boundaries of individual words.

### 在长音轨中找原话

将同一批 73 段英语录音按原顺序拼成 9 条音轨，相邻片段之间以及每条音轨的首尾都留 750 毫秒静音。固定每个原始片段的起止采样点，再进行转写。评测分别检查文件是否正确、返回片段的中点是否落在目标录音里，以及整个时间段是否都在目标录音里。首条和前五条分别计分，另外 73 个缺失短语单独统计空结果。每条引用都通过另一位只读用户重新打开。这个实验可以检查是否跳到了对应录音，无法判断每个字的时间是否准确。

### Long-track results · 长音轨结果

[0.32.0 source](https://github.com/lamp-agent/omnimind/tree/557781c9c9fd56261f49ebb61aa997d9ab3311e4) · [Tiny report](../benchmarks/results/moment/timeline-tiny.json) · [Small report](../benchmarks/results/moment/timeline-small.json)

Each row has 73 positive questions and 73 absent phrases. Times are median clip lengths for first results whose midpoints lie in the correct recording. The two models used the same 8,680,558 samples with English transcription, CPU INT8, four threads, faster-whisper 1.2.1 and CTranslate2 4.9.2.

| Model | Search | First track correct | First midpoint inside | First interval inside | Absent phrases with no hits | Length |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Tiny | Lexical | 69 | 60 | 4 | 1 | 6.55 s |
| Tiny | Literal | 34 | 34 | 33 | 73 | 1.18 s |
| Tiny | Words | 39 | 39 | 38 | 73 | 1.20 s |
| Small | Lexical | 67 | 58 | 4 | 1 | 6.55 s |
| Small | Literal | 38 | 38 | 38 | 73 | 1.17 s |
| Small | Words | 42 | 42 | 42 | 73 | 1.21 s |

With either model, nine first keyword results opened the right file at the wrong midpoint. Keyword retrieval is useful for discovery when a speaker's exact wording is uncertain. A keyword hit on a missing phrase means there were related terms. It does not confirm the phrase was spoken. The stricter quote search missed 31 of 73 positives even with Small in words mode. The stitched tracks have silent gaps and no overlapping speakers.

两个模型都有 9 次关键词检索找对文件却落在另一时段。想找录音线索时，可以先查关键词。需要引用原话时，Small 的 `words` 模式在 73 个问题里返回 42 次，42 个片段全在对应录音内，另有 31 个问题没找到。73 个不存在的短语均未匹配。这些录音之间有静音，无法代表多人抢话、嘈杂会议或中文语音的效果。
