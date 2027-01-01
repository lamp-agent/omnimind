# OmniMind HTTP API

[中文说明](#中文说明) · [LampOS](../integrations/lampos/README.md) · [MCP](mcp.md)

Start the service after [installation](../README.md#try-it-locally). By default it uses the offline local encoder, a single worker and the `.omnimind` directory in the server's working directory. Set `OMNIMIND_HOME` before starting the server to select a different library.

```sh
omnimind serve --host 127.0.0.1 --port 8765
```

Open [the knowledge desk](http://127.0.0.1:8765/) to ingest or search files. The [route browser](http://127.0.0.1:8765/api/docs) and [OpenAPI JSON](http://127.0.0.1:8765/api/openapi.json) are self-contained. These two contract endpoints, the static frontend and the empty [readiness response](deployment.md#readiness-access-and-recovery) at `GET /healthz` do not require a token. The default profile accepts loopback clients only. It gives local processes read and write access to the selected tenant. Configure grants on multi-user machines.

`GET /api/status` and `omnimind status` include `photo_input` for local Gemma, E5-Omni and E5 + Gemma libraries. Its `mode` is the current file input (`jpeg` or `rgb`). The `jpeg` and `rgb` counts cover current standalone image files in all collections visible to this caller. They exclude historical revisions, embedded figures and video frames. Other encoders report null. See [local setup](local.md) for what changes after reimport.

## Follow-up search

Use [Chat](chat.md) at `/?chat` or submit a question with one current evidence ID per selected source. `POST /api/answer` accepts optional `context_ids`. `POST /api/search/sources` requires them and returns evidence hits. Only the search endpoint accepts `include_other_sources`, which defaults to false. Once supplied, all IDs must be valid and accessible in this request. See [the request format](chat.md#http).

`POST /api/search/history` uses one to three [explicit prior questions](chat.md#search-with-earlier-questions). Send a query, `prior_questions` in chronological order and optionally a collection and result limit. The route returns candidate hits. It rejects source IDs.

## A round trip

The example writes `note.txt` to the server's `demo` collection. Changing the client directory has no effect on the destination. Start a separate test server in a POSIX shell with an unused port and a fresh data directory.

~~~sh
scratch=$(mktemp -d) &&
OMNIMIND_HOME="$scratch" OMNIMIND_ENCODER=local omnimind serve --port 8770
~~~

After that server starts, run this client in another terminal. If the test server uses grants, supply a test token with write access to `demo` in `OMNIMIND_CLIENT_TOKEN`. The last two requests search by evidence ID and read an original byte range. Stop the test server with Ctrl+C when finished. Its files remain in `$scratch` in the first shell.

```python
import os

import httpx

token = os.getenv("OMNIMIND_CLIENT_TOKEN")  # client-side variable for this example
headers = {"Authorization": f"Bearer {token}"} if token else {}
with httpx.Client(
    base_url="http://127.0.0.1:8770/api/", headers=headers, timeout=120, trust_env=False
) as api:
    document = api.post(
        "documents",
        data={"collection": "demo", "tags": "astronomy,planets"},
        files={"file": ("note.txt", b"Saturn has ice rings.")},
    ).raise_for_status().json()
    hits = api.post("search", json={"query": "Saturn", "collection": "demo"}).raise_for_status().json()
    print(hits[0]["text"], hits[0]["scores"])
    more = api.post("search", json={"evidence_id": hits[0]["id"]}).raise_for_status().json()
    print(len(more), "other matches")
    original = api.get(
        f"documents/{document['id']}/content", headers={"Range": "bytes=0-5"}
    ).raise_for_status()
    assert original.content == b"Saturn"
```

The remaining HTTP examples use the default local listener on port 8765. For an image, audio or video query, upload a file to `/api/search/media`. This is an ephemeral query. To put a file into the index, use `/api/documents` separately.

```sh
curl --fail http://127.0.0.1:8765/api/search/media \
  -F file=@example.jpg -F "modalities=image,video" -F limit=8
```

In the web app, **Search** returns matching segments by default. Select **One per file** to keep the highest-ranked segment per `document_id`, including when searching with an attachment. Changing the checkbox reruns an active search. Web uploads use the filename as the source. In the same tenant and collection, uploading changed content under that name creates a new revision. To keep two same-named files separately searchable, use different collections or specify distinct `source` values via the API.

## Linking text to media

Editors can open a text or PDF segment, highlight words and choose **Link media**. You can also select text in the dialog. Pick an image, audio clip or video segment from the same collection, check the preview and choose **Confirm link**. Both segments must be current. Linking the same pair again replaces its text range.

Under **Linked media**, open the image or play the recording from the selected time. From **Linked text**, open the original passage with the linked words highlighted. Readers can use both directions. Editors can also select **Unlink** and confirm to remove the connection while keeping both files.

## Checking an answer

In **Ask**, select a citation number or a source card to open the original segment. When the service provides exact quotations in `supports`, the card previews the cited passage. The **Quoted text** panel shows the complete segment, with arrows to move between highlighted passages. Highlights require a verbatim match at the reported position. Connection settings show the configured answer reader.

## Finding sources and moments

To see different documents first, choose the document grouping option or run
`omnimind search "exhibition schedule" --group-by document`. In JSON, set
`"group_by": "document"` in a search, or send the same field in the
multipart media form. Each group returns one representative passage. See
[coverage measurements](mosaic-coverage.md) for the cost of dropping other
passages. The default keeps individual evidence records.

Choose **Moments** for a free-text description. This route accepts one query
and returns candidate intervals. The example assumes a local service.

~~~sh
omnimind moments "first red, then blue, then green" --max-gap 3
curl --fail http://127.0.0.1:8765/api/search/moments \
  -H 'Content-Type: application/json' \
  -d '{"query":"先出现红色，然后出现蓝色，最后出现绿色","limit":5,"max_gap":3}'
~~~

Explicit transitions in English and Chinese can produce two to four clauses.
A single description receives one-window matches. Each ordered result belongs
to one audio or video revision. At most two intervening windows and a gap of
`max_gap` seconds (default 3) are allowed per step. Inspect `segments` for
evidence IDs and play each time range. The outer interval includes the gaps.
Search can return a similar moment even if the requested event never happened.
For a library with labeled near misses, [calibrate a threshold](moment-calibration.md).
Set `min_query_score` in JSON or add `--min-query-score` to the CLI. Values
range from 0 to 1. A full description with no dense match reaching the
threshold yields an empty list. The gate leaves the original ranking intact
when it passes. Omit the field to avoid the extra full-description search on
multi-event queries. See the [video evaluation](moment.md) for false positives.

## Ordered audio and video events

In the web app, choose **Sequence** from the **Hybrid** menu under Search. Describe the two events and set the maximum gap in seconds. Open either match to play the file from that segment. **Swap events** reverses the order and reruns an active search.

```sh
omnimind sequence "red" "blue" --max-gap 5
curl --fail http://127.0.0.1:8765/api/search/sequence \
  -H 'Content-Type: application/json' \
  -d '{"first":"red","then":"blue","max_gap":5}'
```

Each result contains two exact evidence records and their gap in seconds. Two searches retrieve up to 100 authorized audio or video windows per prompt. Only nonoverlapping windows in the same revision are paired. When both reversed scores are available, the requested order must score higher than the reverse. The geometric mean of the two forward scores ranks the best pair for each revision. The default maximum gap is 60 seconds, measured from the end of the first window to the start of the second.

This checks **segment order**. It cannot order events inside one segment. Search can still miss a window beyond the shortlist or match the wrong content. Inspect the two evidence records before relying on the sequence. The generated red/blue test uses separate shots and includes a reversed distractor.

## Data routes

Paths in this table are relative to `/api`. Use JSON unless multipart is specified.

`GET /api/status` returns `sound_index: null` when the sound index is off. Otherwise it reports `mode` (`clap` or `hybrid`), the Chinese query `translation` flag and coverage for the caller’s authorized current audio and video segments. Of `total` segments, `indexed` have been processed, `audible` have sound vectors, and `pending` still need processing. Run `omnimind audio-index` to backfill an existing library.

| Method and path | Input and result |
| --- | --- |
| `GET /status` | Encoder, version, tenant, write permission, `allowed_collections` (null means all), authorized counts, `answer_reader` (default, context, span, quote or [fact](fact-reader.md)), `sound_index` and `perception` configuration |
| `GET /collections` | Per-collection file and evidence counts |
| `GET /documents` | Current documents, optionally filtered by `?collection=` |
| `POST /documents` | Multipart `file`, `collection`, optional `title`, `source`, comma-separated `tags` and the upload options below. Returns document metadata |
| `GET /documents/{id}` | One revision and its hash |
| `GET /documents/{id}/segments` | Ordered evidence in one revision. Use `?offset=0&limit=20` for pagination. Limit 1–100. |
| `GET /documents/{id}/versions` | All revisions of that source, newest first |
| `GET /documents/{id}/content` | Original bytes. Supports HEAD and byte ranges |
| `DELETE /documents/{id}` | Deletes **all revisions** of the source. Returns 204. Add `?if_current=true` to require the selected revision to be current when deletion commits. A superseded or retired selection returns 409. Refresh and confirm the current revision before retrying. |
| `GET /usage` | [Per-grant counts and latency](usage.md) for this worker |
| `POST /policy` | [Policy check](policies.md) by `code`, `department`, `on` (YYYY-MM-DD) and `field`. Optionally narrow by `collection` and `required_tags`. Only `consistent` contains an answer. |
| `POST /ticket` | [Support decision](tickets.md) from a `question` with optional `collection`, `required_tags`, `code`, `field` and `expected` |
| `POST /search/quotes` | [Timed quote](moment-quotes.md) in a transcript or subtitle. Send `phrase` and optional `channel`, `voice` (exact WebVTT label), `match` (`literal`, `words` or `han`), `collection`, `required_tags`, `evidence_ids` and `limit` |
| `POST /evidence/{evidence_id}/regions` | [Locate text on a preview](regions.md) using `quote` and optional `quote_start` and `quote_end` |
| `POST /lookup` | [Complete identifier](evidence-review.md) in current indexed text. Send `code`, optional `required_tags`, `collection` and `limit` (1–10). Returns `hits` and `truncated` |
| `POST /review` | [Review](evidence-review.md) 1–6 current `evidence_ids` with the same optional tag and collection filters. Send `field`, the optional record `code` and optionally `expected` for literal checks, or `question` with optional `require_channels` to use a configured media reviewer |
| `POST /search` | `query`, `evidence_id` or both. Returns ranked evidence. A reference query excludes the seed. Optional `group_by` is `evidence` (default) or `document` |
| `POST /search/pages` | [One result per PDF page](pages.md) for a text `query`, optional `collection` and `limit` (1–100, default 5). Each hit includes the matching revision and page, component ranks and vector indexing coverage. |
| `POST /search/attachments` | [Document search with original attachments](bindings.md#find-attachments-across-a-document). Text `query`, optional `collection`, `limit` (1–20) and `attachment_limit` (1–10). Both limits default to 5. Returns `hits` and `attachments` |
| `POST /search/moments` | Free-text `query`, optional `collection`, `limit`, `max_gap` (default 3 seconds), `min_query_score` and `as_of`. Returns a time range with one to four contributing `segments` |
| `POST /search/sequence` | Two text events `first` and `then`, optional `collection`, `as_of`, `limit` and `max_gap` seconds. One ordered pair of evidence windows per source revision. |
| `POST /search/media` | Multipart `file` and optional `query`. Use `hybrid` or `dense` mode, with optional `collection`, `limit`, `group_by`, `as_of` and comma-separated `modalities` |
| `GET /evidence/{id}` | Exact evidence, with document ID, text, revision, metadata, page or time range |
| `GET /evidence/{id}/preview` | JPEG for visual evidence |
| `GET /evidence/{id}/attachments` | Current text or PDF revision’s explicitly bound media, one entry per media document in source order. Optional `?limit=` (1–100, default 5) |
| `GET /evidence/{id}/related` | Direct attachments first, then neighboring segments and shared entities. Optional `?limit=` |
| `PUT /bindings/{text_id}/{media_id}` | [Bind a text range](bindings.md) to a media segment. Write permission required. Body contains Unicode code-point offsets `start` and `end` |
| `DELETE /bindings/{text_id}/{media_id}` | Remove the binding. Write permission required. Returns `removed` |
| `POST /perceive` | [Model review](perception.md) of selected original media. Required `query`. For one pin send `evidence_id`. To compare 2–6 exact records send `evidence_ids` instead, with optional [response labels](perception.md#return-a-label-for-a-business-workflow) in `choices`. Optional `collection` filters all inputs. The optional `limit` (1–6) controls search only |
| `POST /perceive/media` | Multipart `query`, `file`, optional `collection` and `limit` (1–6). Answer from similar indexed media. |
| `POST /answer` | Text `query`, optional `collection` and `limit`. Returns `answer`, `grounded`, `citations` and [source ranges](answers.md) in `supports` |

Each evidence result reports `is_current` and `retired_at`. A direct reference can point to a retired revision. A search with `as_of` selects the revision active at the requested time, while `is_current` always describes its present status.

A file query is decoded from start to finish. For more than 32 segments, the system keeps the first and last and repeatedly removes interior points with the shortest combined adjacent intervals. The ranker uses the best match across the retained windows. This bounds the number of input embeddings. Short events between samples may be missed. Use a short clip for precise matching. Ingestion still indexes **all** extracted segments. To apply configured OCR, ASR or captions to query uploads, explicitly enable `OMNIMIND_ENRICH_QUERIES=1`. Configured remote parsers or encoders can receive query content.

Use a stable `source` label. The same tenant, collection and source form one revision history. A missing title or source defaults to the uploaded basename, so include a distinct source when different files have the same name. Supplying a URL as a source only sets metadata.

Three optional multipart fields default to `false`. For the first file in a new collection, send `if_collection_empty=true`. The service checks for current documents within that tenant and collection at publication. If the name is taken, it returns 409. Choose another name. Omit this field after the first successful upload.

To update a source while preserving its current metadata, send `keep_title=true` without a title or `keep_tags=true` without tags, or both. For a new source these use the filename and an empty tag list. For a replacement tag list send `tags` alone. Omit both `tags` and `keep_tags` to clear tags. If the source changes while indexing with either preservation option, review the new version after a 409 before retrying.

Search accepts optional `collection`, `limit` (1–100), `modalities` (array of `text`, `image`, `audio`, `video`, `pdf`), `mode` (`hybrid`, `dense`, text-only `lexical`) and timezone-aware ISO 8601 `as_of`. Query strings are limited to 4,096 characters. Hit `id` is the **evidence ID**. Use `document_id` for the corresponding original. Page numbers start at 1. Time offsets are in seconds. Scores rank items within a query and should not be interpreted as probabilities.

The default `OMNIMIND_MAX_UPLOAD_MB` is 512 MiB per file. The server counts wire bytes as they arrive and reserves 64 KiB for multipart framing and fields. JSON requests have a 64 KiB ceiling except for the [MCP bridge](mcp.md) at `POST /api/mcp/tools`, which accepts up to 6 MiB including base64 media. The [media parsers](media.md) have separate content limits. Ingestion waits for indexing to finish. Set appropriate client timeouts for long recordings.

Errors include a `detail` field. Typical status codes are 401 for missing or invalid authorization, 403 for a denied action, 404 for unavailable resources, 413 for oversized input, 422 for invalid requests and 503 for unavailable model processing. Range errors use standard HTTP responses.

## Identity and deployment

Set `OMNIMIND_HOME` to an absolute directory with space for original files, previews and indexes. For token mode, set `OMNIMIND_ACCESS_FILE` before startup to an operator-managed JSON file outside the repository. Each SHA-256 digest must be computed over a distinct high-entropy token. Example structure with a placeholder digest:

```json
{
  "tokens": [
    {
      "sha256": "<64 lowercase hex digits>",
      "tenant": "example",
      "subject": "analyst",
      "collections": ["demo"],
      "write": false
    }
  ]
}
```

Send `Authorization: Bearer <token>` on each data request, including media playback. The service reads grants on each request. `["*"]` grants every collection in the specified tenant. A write grant permits ingestion **and** deletion. To revoke access, remove the record and replace the grant file atomically. An in-flight request keeps the identity it started with. Changes to environment variables require a restart.

Keep client tokens out of URLs, logs, source files and manifests. Serve the UI and API from the same origin. An external deployment needs authenticated access, TLS, correctly forwarded host and scheme, trusted proxy settings, capacity limits and a dedicated data directory. The [LampOS bridge](../integrations/lampos/README.md) uses its own signed requests and mappings when enabled. Local-only mode also limits that bridge to loopback.

## 中文说明

[制度核对](policies.md)使用 `POST /api/policy`，按制度编号、适用部门、业务日期和字段核对有效条款。[工单核对](tickets.md)使用 `POST /api/ticket`。[逐字定位](moment-quotes.md)使用 `POST /api/search/quotes`，按[字幕署名](moment-quotes.md#按字幕署名查原话)筛选时加 `voice`，[图片和 PDF 引文位置](regions.md)使用 `POST /api/evidence/{evidence_id}/regions`。使用同一身份请求 [`GET /api/usage`](usage.md) 可查看当前进程的调用情况。收到 429 时按响应头 `Retry-After` 建议的秒数等待。

用 [`POST /api/lookup` 和 `POST /api/review`](evidence-review.md) 按完整编号、型号和固件标签查找并核对当前资料。传入字段名时只比对原文。传入问题时会把选中的原件样本发给配置的媒体模型。

通过[对话窗口](chat.md#中文说明)追问时，向 `POST /api/answer` 传 `context_ids` 可限定 1 至 6 份当前资料。只检索证据请用 `POST /api/search/sources`。资料失效时需重新选择。

未限定来源时，可用 `POST /api/search/history` [结合近期问题检索](chat.md#结合最近的问题查资料)。按时间顺序显式发送一至三个用户问题，返回候选原件。

按页检索 PDF 使用 `POST /api/search/pages`。发送 `{"query":"租金支出","limit":5}`，可返回最多 5 页，每页一个真实片段。需要额外的整页图文向量时，见[页面索引说明](pages.md#中文说明)。

可用 `POST /api/search/attachments` 在一次请求中查找文档及其明确关联的附件。请求示例为 `{"query":"展厅","limit":5,"attachment_limit":3}`。返回的 `hits` 为主结果，`attachments` 最多包含三份其他原件。已有片段 ID 时用 `GET /api/evidence/{id}/attachments` 查看所在文档的关联原件。[原文范围和版本规则](bindings.md#中文说明)。

服务默认使用本机回环地址。打开首页后可导入资料、上传查询样本、查看原件和引文。访问 `/api/docs` 可离线展开每个接口的参数，`/api/openapi.json` 提供机器可读契约。[读写示例](#a-round-trip)会上传测试文件。请在启动测试服务时指定独立的 `OMNIMIND_HOME` 和端口，切换客户端工作目录无法隔离写入。

- 入库时指定稳定的 `source`，同一租户、知识库与来源对应一组历史版本。省略时默认取上传文件名。**删除文档会删除该来源的全部版本**。 多人共用时建议带 `?if_current=true`，要求删除时仍为选中的当前版本。工作台会自动带上这个参数。资料已更新或撤下时返回 409，刷新后重新确认。省略参数时，用历史版本编号也能删除整组资料。
- 搜索返回的 `id` 对应证据，`document_id` 对应原件。使用带时区的 `as_of` 查询历史版本。音视频时间使用秒，文档页码从 1 开始。
- 上传第一份资料时可带表单字段 `if_collection_empty=true`，仅当本租户的目标知识库无当前资料时才能发布。名称已被使用时返回 409。首份成功后请省略该字段。
- 同源更新时可用 `keep_title=true` 沿用当前标题，或用 `keep_tags=true` 沿用当前标签。可以同时启用两项，请不要同时提供相应的新值。新来源默认取文件名且不带标签。省略 `tags` 和 `keep_tags` 会清空标签。沿用元数据时，如果索引期间同源资料有变，服务返回 409，请核对后重试。
- 网页「检索」默认显示匹配片段。勾选「每份资料一条」后，每个 `document_id` 只显示排名最高的片段。附件查询也支持此选项。网页上传以文件名作为来源，同一租户和集合中用同名文件上传新内容会发布新版本。若两份同名资料都需独立检索，请分集合上传，或通过接口传入不同的 `source`。
- 有写权限时，在文本或 PDF 片段中选中原文，点击「关联媒体」，也可在弹窗内选字。选择同一知识库中的图片、音频或视频片段，核对预览后点击「确认关联」。两端均需为当前版本。再次关联同一对片段会更新选文范围。
- 在「已关联媒体」中可查看原图或从目标时刻播放，在「已关联原文」中可回看高亮原话。只读用户也可双向查看。有写权限者点击关联旁的叉号并确认「解除关联」可移除连接，两个文件均保留。
- 在「问答」中点击引用编号或来源卡片可查看原始片段。服务返回 `supports` 时，卡片预览命中原话，「引用原文」面板显示完整上下文，可用箭头切换同一片段中的多处高亮。只有位置和文字均吻合时才高亮。连接设置中可查看当前问答模式。
- 图片、音频或视频可直接作为一次性查询上传。也可用已有结果的 `evidence_id` 继续查相似内容。
- 在网页「检索」下展开「混合检索」，选择「先后顺序」。分别描述两个事件，设置前一片段结束到后一片段开始的最大间隔（秒）。点击任一结果片段可定位播放，点击「交换顺序」可反向检索。
- `GET /api/status` 的 `sound_index` 为 `null` 表示声音索引关闭。开启后，连接设置中可查看授权范围内当前音视频片段的索引进度。若 `pending` 大于零，管理员可运行 `omnimind audio-index` 补建索引。
- 多用户部署需要配置 `OMNIMIND_ACCESS_FILE`，每个调用方绑定所属租户、可用知识库和读写权限。授权表只存令牌摘要。业务方只读使用时应设置 `write: false`。
