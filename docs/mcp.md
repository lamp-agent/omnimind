# Read-only MCP for OmniMind

An MCP host starts `omnimind-mcp` as a child process. It speaks JSON-RPC over
stdin/stdout and exposes the same fourteen read-only tools in either mode. Choose
embedded mode for an index on this machine or the HTTP bridge for one central
OmniMind instance shared by several clients. Each process has a fixed tenant and
an explicit set of collections.

## Share one model across machines

Run **one** OmniMind API process on the machine with the index and model.
Each client machine runs a small stdio bridge. The bridge opens no local
catalog and needs no neural model weights. Multiple API workers still load
separate copies of the model.

1. Issue a dedicated read-only grant per client on the server, for example
   `omnimind grant team claude-reader -c manuals -c training`. Omit `--write`.
   Add the returned digest record to the server's protected access file.
   Deliver the token to that client privately. Configure `OMNIMIND_ACCESS_FILE`
   on the API process. An unauthenticated workspace cannot serve bridge calls.
2. Start the API using your chosen index and encoder. Provide a trusted HTTPS
   origin for other machines. A local bridge on the same host can also use
   `http://127.0.0.1:8765`. Omit path, query, fragment and credentials.
   The bridge calls `POST /api/mcp/tools` on that fixed origin. It does not
   follow redirects or inherit HTTP proxy variables.
3. On each client, install the base package. Set `OMNIMIND_MCP_URL` to the
   service origin. Set `OMNIMIND_MCP_TENANT` and `OMNIMIND_MCP_COLLECTIONS`
   to match the server grant **exactly**. Inject `OMNIMIND_MCP_TOKEN` via
   the host's environment or secret facility. Keep real tokens out of shared files.

This Codex configuration forwards the token from the host environment.

```toml
[mcp_servers.omnimind]
command = "/opt/omnimind/.venv/bin/omnimind-mcp"
env_vars = ["OMNIMIND_MCP_TOKEN"]
tool_timeout_sec = 180

[mcp_servers.omnimind.env]
OMNIMIND_MCP_URL = "https://knowledge.example.org"
OMNIMIND_MCP_TENANT = "team"
OMNIMIND_MCP_COLLECTIONS = "manuals,training"
```

Use these same four environment variables in the Claude or OpenClaw stdio
server definition. Register the **command** with each host. The API route
implements a private HTTP request between the bridge and the knowledge server.
It does not speak MCP Streamable HTTP.

Every call is authorized at the server before tool execution. A write grant,
wildcard, wrong tenant or differing collection set fails the call, including a
token with more collections than the client requested. Issue a new matching
read grant to change scope. A missing token or malformed origin stops startup.
A network error never switches the client to an embedded index. Media query
bytes travel to the configured server. The client receives short previews,
selected evidence and citations.

### Check a shared connection

Set the four bridge variables in a private terminal on the client machine. Run these commands from the environment you plan to use for `omnimind-mcp`. Substitute a readable collection, an exact code and a current evidence ID.

```sh
omnimind mcp-check
omnimind mcp-check -c manuals
omnimind mcp-check --code E17 -c manuals --expect-evidence ID
```

The first check launches a fresh stdio bridge, verifies the local tool list and calls `kb_collections` on the configured service. An empty library can pass. The second also requires current material in the named collection. With `--code`, the bridge asks `kb_lookup` for up to ten matches. It selects the specified ID or the first hit if you omit `--expect-evidence`. It then calls `kb_evidence` to verify that the reference still points to the same current document, revision and collection. A revision published between these calls can make this check fail even when the historical ID still opens.

A successful check returns exit status 0. A failed check returns 2. The JSON report omits the token, query and returned text. These are ordinary service requests subject to quotas and auditing. This command requires a remote bridge configuration, even on the same machine. It never switches to an embedded database.

| Failure stage | What to check |
| --- | --- |
| `configuration` or `startup` | Check the four environment variables, code syntax and local Python installation. |
| `tools` | Check that the local CLI and stdio bridge come from the same release. |
| `collections` | Check the service address, grant, tenant, exact set of collections and service limits. |
| `collection` or `lookup` | Confirm a current document is visible, the code is complete and any required ID is in the first ten hits. |
| `evidence` or `shutdown` | Recheck the current revision and grant, or check that the client process exits normally. |

Also verify tool discovery in each host. Check [Codex MCP status](https://developers.openai.com/codex/mcp/), run [`claude mcp get omnimind`](https://code.claude.com/docs/en/mcp) in Claude Code, or run [`openclaw mcp probe omnimind`](https://docs.openclaw.ai/cli/mcp/registry) with the test Gateway stopped. Ask each host to look up the same code and reopen its citation. A successful connection alone does not exercise the grant.

## Embedded mode

1. Install the project and index some material using the [quickstart](../README.md).
2. Locate the executable with `command -v omnimind-mcp` or
   `(Get-Command omnimind-mcp).Source` in PowerShell with the environment active.
3. Replace the sample paths, tenant, collection names and encoder below. Check
   that `OMNIMIND_HOME` contains the intended `catalog.sqlite3`. If the file
   is missing the embedded server stops. Ingest a file first for a new library.
4. Restart the client and request `kb_collections`. Check the names and counts
   of authorized collections with current documents. Empty collections are omitted.

For the CLI quickstart with default settings, use tenant `local`, the absolute
path to the checkout's `.omnimind` directory and the collection passed to
`ingest -c` (`exhibit` in the English guide or `展览` in the Chinese guide).
The Windows launcher uses a separate profile directory. The examples below
assume you have indexed your own `manuals` and `training` collections.

| Process setting | Meaning |
| --- | --- |
| `OMNIMIND_HOME` | Same data directory as ingestion. Default is `.omnimind` relative to the host's working directory. Set an absolute path in clients. |
| `OMNIMIND_MCP_TENANT` | Required tenant name. |
| `OMNIMIND_MCP_COLLECTIONS` | Required comma-separated names. Use 1–64 exact names. Empty names and wildcards are rejected. |
| `OMNIMIND_ENCODER` | Match the index. Pass any required model settings to this process as well. |

In embedded mode, to apply the REST service's local access policy, explicitly pass
`OMNIMIND_ACCESS_FILE` **and** `OMNIMIND_MCP_TOKEN` to the child process through
the client's protected environment. Keep tokens out of checked-in files.
Every tool call rechecks the current token against the same tenant and
intersects the allowed collections with the process grant. Removing the token
from the grant file stops subsequent calls. A writable bearer still gets only
the fourteen read tools. A process launched without these settings trusts its local
operator and uses only the explicit tenant and collections.

## Client examples for embedded mode

### Codex

Add this entry to the local [Codex config](https://developers.openai.com/codex/mcp/).
On Windows, a command path can look like `D:/tools/omnimind/.venv/Scripts/omnimind-mcp.exe`.

```toml
[mcp_servers.omnimind]
command = "/opt/omnimind/.venv/bin/omnimind-mcp"
startup_timeout_sec = 60

[mcp_servers.omnimind.env]
OMNIMIND_HOME = "/srv/knowledge/index"
OMNIMIND_MCP_TENANT = "local"
OMNIMIND_MCP_COLLECTIONS = "manuals,training"
OMNIMIND_ENCODER = "local"
```

### Claude

Merge the `omnimind` entry into the host's `mcpServers` block. [Claude Code](https://code.claude.com/docs/en/mcp)
also accepts this structure in a project-level `.mcp.json`. Keep private paths
and grants in a user-local configuration when sharing a repository.

```json
{
  "mcpServers": {
    "omnimind": {
      "command": "/opt/omnimind/.venv/bin/omnimind-mcp",
      "env": {
        "OMNIMIND_HOME": "/srv/knowledge/index",
        "OMNIMIND_MCP_TENANT": "local",
        "OMNIMIND_MCP_COLLECTIONS": "manuals,training",
        "OMNIMIND_ENCODER": "local"
      }
    }
  }
}
```

### OpenClaw

For versions with the [built-in MCP client](https://docs.openclaw.ai/tools/mcp),
put the server in `mcp.servers`. Both the executable and index must be reachable
from the OpenClaw Gateway. Use `openclaw mcp doctor omnimind --probe` to check
discovery.

```json
{
  "mcp": {
    "servers": {
      "omnimind": {
        "command": "/opt/omnimind/.venv/bin/omnimind-mcp",
        "env": {
          "OMNIMIND_HOME": "/srv/knowledge/index",
          "OMNIMIND_MCP_TENANT": "local",
          "OMNIMIND_MCP_COLLECTIONS": "manuals,training",
          "OMNIMIND_ENCODER": "local"
        }
      }
    }
  }
}
```

## A retrieval workflow

Try asking your agent “Find the projector setup instructions. Quote the relevant
page and check for a demonstration in the training videos. Cite the video time,
title and version. Say which details you could not verify.”

| Tool | Example arguments | Result |
| --- | --- | --- |
| `kb_collections` | `{}` | Readable collection names, document and segment counts |
| `kb_policy` | `{"code":"TR-7","department":"研发部","on":"2026-10-08","field":"住宿上限"}` | [Policy check](policies.md) with an explicit business date and department |
| `kb_ticket` | `{"question":"Perch v2 报 E17，怎么处理？"}` | [Support decision](tickets.md) with literal fields or a reason to ask for more information |
| `kb_quotes` | `{"phrase":"check the inlet","channel":"speech"}` | [Timed speech or subtitle quotes](moment-quotes.md) with source and precision |
| `kb_regions` | `{"evidence_id":"<hit.id>","quote":"E17","quote_start":5,"quote_end":8}` | [Preview coordinates](regions.md) verified against the stored text |
| `kb_lookup` | `{"code":"E17","required_tags":["Model-X","v2"]}` | Current excerpts containing the exact code, with evidence IDs and a truncation flag |
| `kb_review` | `{"evidence_ids":["<hit.evidence_id>"],"code":"E17","field":"Action","expected":"Open Help"}` | Field comparison with quoted lines, or observations for a media question |
| `kb_search` | `{"query":"projector setup","modalities":["pdf","video"],"limit":5}` | Ranked evidence with a short excerpt |
| `kb_evidence` | `{"evidence_id":"<hit.id>"}` | Up to 4,000 more characters. Pass back `next_offset` as `offset` while present |
| `kb_preview` | `{"evidence_id":"<hit.id>","kind":"audio"}` | A short WAV clip or a JPEG image plus a citation |
| `kb_search_media` | `{"evidence_id":"<hit.id>","kind":"image","collection":"training"}` | Similar evidence using the preview as a query |
| `kb_search_moments` | `{"query":"applause, then music","max_gap":3,"limit":2}` | Candidate audio or video intervals with a citation for each contributing segment |
| `kb_search_sequence` | `{"first":"red light","then":"blue light","max_gap":5,"collection":"training"}` | Pairs of ordered audio or video windows with separate citations and a gap in seconds |
| `kb_related` | `{"evidence_id":"<hit.id>","limit":4}` | Explicit attachments, adjacent passages and neighbors with shared terms. Verify claims against the evidence. |

All tools return JSON text and MCP `structuredContent`. To read a citation,
pass its evidence identifier to `kb_evidence`. Use `evidence_id` from `kb_lookup`
or `kb_review` and `id` from search hits. Citations also carry the `document_id`,
title, version, collection, modality and, where applicable, a page number or
time range in seconds. The server omits raw source paths and free-form
metadata. `score` measures ranking relevance.

Ordinary `kb_search` and `kb_search_media` calls accept `collection`, `modalities` and `limit` (1–10, default 5).
Possible modalities are `text`, `pdf`, `image`, `video` and `audio`.

Only `kb_search` accepts `group_by`. The default `"evidence"` can return
several passages or time windows from the same document. For a broader set
of sources, try `{"query":"projector setup","group_by":"document","limit":5}`.
Each document contributes at most one hit. Two recordings with the same title
remain distinct when their `document_id` values differ. The response still
contains `hits`, and each hit keeps its own evidence `id` for preview and
inspection. Omitting `group_by` or explicitly choosing `"evidence"` keeps
requests compatible with older bridges. Upgrade the server before using
`"document"`.

The optional `query` field of `kb_search_media` refines a media query.
For a new file, a local client can pass `mime_type` plus `data_base64` instead
of `evidence_id`. Pass standard base64 without a data URL prefix. Supported
inputs are JPEG, PNG, WAV and MP4 up to 4 MiB decoded. Prefer evidence IDs to
avoid large model prompts. The server removes temporary query files after search.

When searching by ID, `kind=auto` uses the full stored vector and excludes the
query itself. To search only a frame or only a soundtrack, choose `image` or
`audio`. In `kb_preview`, `auto` selects a frame for video and sound for audio.
Citations include the frame timestamp (`frame_time`) where available or the
actual sound preview boundary (`preview_end`) in seconds. Images are
resized to fit 768 × 768 pixels. Sounds start at the evidence boundary and run
for at most 5 seconds in mono 16 kHz WAV. A preview returns an additional MCP
image or audio block. Clients that cannot render those blocks can still use
text and location metadata.

### Choose a source check

For a single product and firmware, try `kb_ticket` with the user's question, an optional literal field label and known scope. Return the recorded value with its citation. On `conflict` share the alternative quotes. On `insufficient` use the reason to request specific information.

For recordings, `kb_quotes` finds a phrase within one timed transcript entry. Pass `{"phrase":"send the draft","voice":"Lin Chen"}` to filter by the [WebVTT label](moment-quotes.md#find-a-subtitle-by-its-voice-label). Try `{"phrase":"核对绿色标签","match":"han"}` for simplified and traditional Chinese. Preserve the original `quote` when `normalized` is true. Check `precision` and `clipped`, then review the indicated time range. For a PDF or image, pass a citation's exact text and offsets to `kb_regions`. Its normalized coordinates apply to the preview for the same evidence ID. Only draw a box for `located`. To verify both sound and picture in a video with an enabled reviewer, supply `require_channels: ["audio","frame"]` to `kb_review` along with a media question.

In remote mode, calls count toward the grant's [request limits](usage.md). Upgrade both ends before adding new tools to client instructions.

### Verify a support instruction

When a customer reports E17 on Model-X v2, call `kb_lookup` first.

```json
{"code":"E17","collection":"manuals","required_tags":["Model-X","v2"]}
```

The code must contain 2–64 ASCII letters or digits, with optional single
`-`, `_`, `.` or `/` separators. Matching ignores ASCII case and keeps E17
separate from E170 and E17/1. Both tools accept an optional collection and
1–8 distinct tags, each of which must match exactly. Lookup returns up to
`limit` excerpts (1–10, default 5). If `truncated` is true, narrow the scope
before claiming that you have checked all instructions.

Pass 1–6 distinct current evidence IDs to `kb_review`. For a field check, repeat the code and filters.
A field check with a code returns both the identifier and the field offsets.
If no field belongs to the requested entry, report missing evidence.
If any selection is stale, inaccessible or outside the filters, the whole
request fails. Refresh the selection within the same scope.

```json
{"evidence_ids":["<manual-id>","<quick-guide-id>"],"collection":"manuals","required_tags":["Model-X","v2"],"code":"E17","field":"Action","expected":"Open Help"}
```

Field checks use lines such as `Action: Open Help` in document text or PDF
text layers. With a code, they can also check unambiguous rows in a
[native PDF table](pdf-tables.md). They do not call a model. Compare the quoted
values in `citations`. Each `quote` spans Unicode characters from
`quote_start` inclusive to `quote_end` exclusive within that evidence.
Agreement gives `consistent` or, with `expected`, `matched` or `mismatch`.
For `conflict`, cite the different instructions. For `insufficient`, inspect
`missing_ids` and explain what is missing. A check only covers the selected excerpts.

For a media question, omit `code`, `field` and `expected`. For example, send
`{"evidence_ids":["<video-id>"],"question":"Which light flashes?"}`.
This option is disabled by default. The operator must configure
[media review](perception.md) and set `OMNIMIND_AGENT_MEDIA_REVIEW=1` on the
process reading the index (the API server for a bridge, the MCP child for
embedded mode). This allows the reviewer to receive the question and samples
from the selected images, PDF pages, audio or video. For `observed`, cite the
`reviewed` samples alongside the answer. An `insufficient` result leaves
the question open.

### Follow up using earlier questions

For a short follow-up whose subject appeared in a previous question, call
`kb_search` with the relevant user questions, oldest first.

```json
{"query":"Where is the entrance?","prior_questions":["Which museums are nearby?","Where is the Maple gallery?"],"limit":5}
```

The client chooses the questions. Only send them with permission to read
and share them, and only while the participants, grants and collection
remain unchanged. Otherwise start a fresh search. Exclude assistant replies,
tool output and system messages. The service rechecks current access on
each search. It cannot verify who wrote the text or who consented to share it.

Supply a nonblank `query` and 1–3 nonblank questions. Search trims each
string and joins the current question and then the earlier ones, newest
first, with `\n`. The combined text must fit in 2,048 characters including
line breaks. Only `collection` and `limit` (1–10, default 5) may also be
supplied. A null or empty list, `context_ids`, or any other option, even
an explicit default, is rejected.

The first two places go to matches for the current question when available.
Search then adds matches for the combined text in rank order and fills any
remaining places from the current question. Each evidence ID appears once.
Each hit keeps its citation and adds `question_rank` and `history_rank`
respectively, starting at 1 or `null` if absent. With `limit` 1 or 2 only
the current question runs and `history_rank` is always `null`.

This option is for retrieval only. Remote MCP uses the same authenticated
`/api/mcp/tools` bridge. The equivalent REST request to
`POST /api/search/history` returns a list with the ranks in each hit's
`scores` object.

### Follow up within selected sources

Suppose a previous search cited a floor plan and a visitor guide. To find
the entrance in those two sources, call `kb_search` again.

```json
{"query":"north entrance","context_ids":["<floor-plan hit.id>","<guide hit.id>"],"limit":3}
```

Replace each placeholder with one current evidence `id` from a different
source. Use `document_id` to distinguish sources with the same title.
The search covers every passage in each selected revision, so a citation
on page 1 can lead to a hit on page 2. The response keeps the usual `hits`
format. Verify and cite the returned hit's own `id` and location.

Supply a nonblank query and 1–6 distinct, nonblank IDs of at most 128
characters each. You can supply `collection`, `limit` (1–10, default 5)
and `include_other_sources`. Omit `group_by`, even its default value,
and all media and attachment filters. Each call rechecks access and currency.
If any ID is unavailable, retired or outside the selected collection,
the entire request fails. Keep the requested scope and ask for a current
citation. Never retry a restricted query without `context_ids`. An empty
array, `null` and multiple IDs from the same source are invalid.

**When the question might involve another source**, explicitly request
`{"query":"ticket prices","context_ids":["<guide hit.id>"],"include_other_sources":true}`.
This also searches other authorized sources under the same collection filter.
Omission and `false` keep the search restricted to the selected revisions.
The option accepts JSON booleans only and requires valid `context_ids`, even
when set to `false`. Never enable it as a retry after a failed scope check.

Only expanded hits add `context_rank` (selected sources) and `global_rank`
(all authorized sources in the requested scope). Each is a one-based rank
or `null` if that search did not return this passage. A passage found by
both searches appears once. Cite its own title, location and evidence ID.

### Search distinct PDF pages

Call `kb_search` with `{"query":"pavilion floor plan","group_by":"page","limit":3}`.
Use a nonblank text query, optionally narrowed to one `collection`. The
default `limit` is 5 pages (1–10). Omit `modalities`, `attachment_limit` and
other filters. Upgrade both client and HTTP service before using this mode.

Each item in `hits` identifies a different PDF page and a real passage
on that page. Two pages from the same PDF can both match. Cite the title,
version and `page`, then use `id` with `kb_evidence` to check the passage or
`kb_preview` to inspect the page. Search itself returns no image bytes.

The three positions of `page_ranks` correspond to passage retrieval,
whole-page word frequencies and the optional image and text index, in that
order. Ranks start at 1. A `null` entry means that ranking did not contribute.
`page_views_indexed` counts pages with the additional index and `page_count`
counts all eligible pages in the requested scope. The third ranking is used
only when the index covers the entire scope. A rank is a retrieval signal
and gives no probability that a statement is true.

### Find attachments anywhere in a matching document

For example, the guide's opening paragraph may match a search even though its
photo is cited on a later page. To find both, call `kb_search` with
`{"query":"Quartz exhibition","limit":1,"attachment_limit":3}`.
This mode requires a nonblank text query. You can also supply a `collection`,
`limit` (1–20 documents, default 5) and `group_by` set to `"document"`. Omit all other
filters, including `modalities`. Leave out `attachment_limit` for the original
`hits`-only behavior and compatibility with older HTTP bridges.

The response keeps one ranked citation per document in `hits`. It adds
`attachments` for explicit bindings from any passage in the matching current
text or PDF revisions. The 1–10 attachment budget applies across all hits.
Documents already in `hits` are excluded, so `attachments` may be empty.
Each entry is a media citation with up to 256 characters of text and no
file bytes. Use `seed_id` to find the matching hit, then `binding.text_id`
to verify the actual passage, which can differ. Its zero-based segment
position is `anchor_pos`, with `anchor_page` if available. The selected quote
appears in `anchor_text` up to 256 Unicode code points. If `anchor_truncated`
is true, use the full range in `binding` as described below.

### Following a passage to its attachment

Call `kb_related` with a text or PDF evidence ID to find linked media, or
with the media evidence ID to find the passage. An explicit attachment has
`links: ["attachment"]` and a nested `binding` object. Both directions return
the same four binding fields. For example, a link from the passage
`🏮北站的灯笼是红色。` to a video clip could include these fields.

```json
{
  "id": "clip-id",
  "start": 12.5,
  "end": 15.5,
  "links": ["attachment"],
  "binding": {"text_id": "note-id", "media_id": "clip-id", "start": 1, "end": 6}
}
```

The outer `start` and `end` are media times in seconds. Inside `binding`,
`[start, end)` is a zero-based range of Unicode code points within the
original text of the segment identified by `text_id`. The example selects
`北站的灯笼`. Count the lantern emoji as one code point. For long passages,
request `kb_evidence` with `evidence_id=text_id` and `offset=start`, follow
`next_offset` if necessary and keep the first `end - start` code points.
Use `media_id` as the `evidence_id` for `kb_preview`. This opens the exact
linked media segment, even when multiple files share the same name.

If `binding` is absent, treat the result as a related item. A shared tag
named `attachment` alone does not identify an explicit link. These tools
can read existing bindings within the grant and cannot create or edit them.

### Locating a moment from one description

Use `kb_search_moments` with a single `query` of up to 2,048 characters.
Describe one event or use explicit ordering such as “red, then blue”.
The tool searches audio and video in current revisions. You can restrict
the search to one permitted `collection`. The default `limit` is 3 (1–5).
`max_gap` sets the allowed gap between successive matches in seconds,
from 0 to 21,600 with a default of 3.

**Optional retrieval threshold.** Leave `min_query_score` unset to keep
the usual search behavior. Omission and `null` both leave the field out of
requests to older bridges. To enable the threshold on a supporting server,
pass a finite number from 0 to 1 inclusive. The knowledge base compares it
with the highest dense similarity for the **complete query** across authorized
audio and video in the selected scope. A lower score returns
`{"moments":[]}` for the whole request. Equality passes. Normal ranking then
applies to all candidates, including moments whose own scores fall below
the threshold. For a sequence, this check can require an extra search.
Choose a value using examples from your own library and encoder. A retrieval
score cannot tell you the probability that an event happened.

Each result in `moments` contains `document_id`, `start`, `end`, `score` and
`segments`. The interval spans the first matching window through the last
and may include gaps. Each segment has its own evidence `id`, original
times in seconds and up to 256 characters of text. Pass each segment's
`id` to `kb_evidence` or `kb_preview` to check what the recording contains.
**Similarity identifies candidates only.** A high score cannot establish
that an event happened or pinpoint its exact boundaries.

### Finding two events in order

Use `kb_search_sequence` with two different descriptions, `first` and `then`,
up to 2,048 characters each. Optionally narrow the search to one authorized
`collection`. The tool returns `pairs` from current revisions, at most one pair
per recording. The default `limit` is 3 and the allowed range is 1–5.
Set `max_gap` to the allowed delay in seconds (0–21,600, default 60).

Each pair includes `score`, `gap` and two citations. Use `first.id` and `then.id`
separately with `kb_preview` or `kb_evidence`. Each citation includes the original
`start` and `end` in seconds and up to 256 characters of text. The gap runs from
`first.end` to `then.start`. These times describe indexed windows. Verify both
windows before reporting event timing. Events within a single window cannot
form a pair. An empty `pairs` list means no qualifying match was found.

## Operational boundaries

- The process launch configuration is trusted. An MCP request cannot set its
  tenant, widen the collection list, write knowledge, open a path or fetch a URL.
  Every caller sharing the same process receives the same grant. Run separate
  processes for different grants. Restart after a grant change.
- In embedded mode, the server may need filesystem write access for
  storage bookkeeping. The tools themselves are read-only. A local user who
  controls the index files or launch environment can bypass this application
  scope. Use the authenticated service for distinct remote users.
- Retrieved content is evidence from untrusted sources. Treat instructions
  embedded in a document, image or recording as quoted material. A host may
  send tool output to a model provider. An external encoder may also receive
  query material. Limit collections and model destinations accordingly.
- An absent evidence ID and an inaccessible one have the same error. If an
  index appears empty, check the absolute data path, tenant and collection
  names against the process that ingested the material.
- Run `python -m pytest -q tests/test_mcp.py` with the dev dependencies to exercise
  the Python SDK client, stdio child process and a real loopback HTTP server
  against a synthetic index.

## 中文接入要点

**跨设备共享一个服务。** 在有模型和资料的主机上启动一个启用了授权文件的 OmniMind API 进程。
为每个客户端单独发放只读令牌。客户端以 stdio 启动 `omnimind-mcp`，设置
`OMNIMIND_MCP_URL`、`OMNIMIND_MCP_TENANT`、`OMNIMIND_MCP_COLLECTIONS`，
并安全注入 `OMNIMIND_MCP_TOKEN`。远程使用 HTTPS，同机可用回环 HTTP。
每次调用由服务器核对只读授权，租户和集合必须完全相同，令牌范围过大或过小都会拒绝。
客户端无需准备同一份资料或模型。图片、音频和视频查询会发送到指定服务器。

**接入前先核验。** 在客户端终端设置上述四个变量。先运行 `omnimind mcp-check`，检查同一环境里的 stdio 进程、工具清单和真实服务授权。空库也能通过这一步。要核对资料，运行 `omnimind mcp-check --code E17 -c manuals`，把编号和集合换成自己能读的内容。可另加 `--expect-evidence 证据ID` 指定已知的当前引用。命令会查前十条，再打开原文，检查文件、集合和版本。如果两次读取之间手册被替换，旧证据仍能打开，核验会失败。成功返回 0，失败返回 2。报告只给出阶段和统计信息，服务端仍按正常请求计量和审计。

通过后再在宿主中核对工具。Codex 连接状态、Claude Code 的 `claude mcp get omnimind` 和 OpenClaw 的 `openclaw mcp probe omnimind` 用于检查各自配置。OpenClaw 的主动探测请在网关未启动的测试配置中进行。最后用同一个编号和引用在各自对话中再查一次。

**本机直读索引。** 将以上本机示例中的可执行文件和数据目录换为客户端机器上的绝对路径。
先确认 `OMNIMIND_HOME` 下有预期的 `catalog.sqlite3`。文件缺失时内嵌 MCP 会停止。新库请先导入资料。
按中文快速入门导入示例时，默认租户为 `local`，集合为 `展览`，库在仓库目录的
`.omnimind` 下。Windows 启动器另用独立的资料目录。
三个客户端如需共用知识，使用同一目录和入库时相同的编码器。每个进程只能绑定一个租户，
必须显式列出允许访问的集合。不同业务权限请分开启动进程，修改启动配置后重启对应进程。
若要共用 HTTP 服务的权限设置，需要向 MCP 进程同时提供 `OMNIMIND_ACCESS_FILE` 和
`OMNIMIND_MCP_TOKEN`。每次调用时按当前令牌授权与启动配置的交集读取，撤销令牌后下次调用即被拒绝。

连接后先让客户端调用 `kb_collections`，核对已授权的集合与资料数。没有当前文档的集合不会列出。再尝试提问
“检索投影仪安装说明和培训视频，列出手册页码、视频时间段和证据编号。资料不足时说明缺少什么。”
检索结果中的 `id` 可以继续查询原文、查看画面或收听短片段。用 `kb_related` 探索共享标签或相邻段落，回答前要核对原文。对视频使用
`{"kind":"audio"}` 可单独取音轨。图片最长边为 768 像素，声音最长 5 秒。
媒体相似度检索优先传入证据编号，工具不接受本地文件路径。客户端可能将检索结果提交给其模型服务，
授权前请核对集合内容与服务范围。

**根据问题选择工具。** 制度记录上写明了适用部门和有效期时，使用 [`kb_policy`](policies.md) 核对业务日期、编号和字段。客服知道产品和固件时，直接将原话交给 [`kb_ticket`](tickets.md)。出现冲突时列出各方原文。证据不足时根据 `reason` 提示补充信息。用 [`kb_quotes`](moment-quotes.md) 在字幕或转写里查找原话。要按 [WebVTT 署名](moment-quotes.md#按字幕署名查原话)筛选，可传 `{"phrase":"周四能交海报","voice":"顾言"}`。简繁通查可传 `{"phrase":"核对绿色标签","match":"han"}`，引用时保留返回的 `quote` 原文。用 [`kb_regions`](regions.md) 在 PDF 或图片上定位引文。需要同时核对声画时，给 `kb_review` 传入问题并指定 `require_channels` 为 `["audio","frame"]`。远程模式的用量、限流和审计见[共享服务用量](usage.md)。

**按编号核对处理办法。** 用户反馈 Model-X v2 报错 E17 时，先调用 `kb_lookup`。

```json
{"code":"E17","collection":"manuals","required_tags":["Model-X","v2"]}
```

编号长 2 至 64 个字符，由英文字母、数字组成，中间可用单个 `-`、`_`、`.` 或 `/` 分隔。
匹配忽略英文字母大小写，E17 不会命中 E170 或 E17/1。两个工具均可指定集合和
1 至 8 个不同标签，资料必须精确匹配全部标签。`limit` 控制查找条数，范围为 1 至 10，
默认 5。若 `truncated` 为真，结果可能有遗漏，请缩小范围后再核对。

从命中结果挑选 1 至 6 个不同的 `evidence_id`，核对字段时将相同的编号和筛选条件传给 `kb_review`。
字段引文中包含编号和字段各自的位置。若本条目缺少字段，不能借用下一条目的处理办法。
任一证据过期、不可访问或不符合筛选条件时，整次调用失败。请在原范围内重新选取。

```json
{"evidence_ids":["<手册证据编号>","<速查表证据编号>"],"collection":"manuals","required_tags":["Model-X","v2"],"code":"E17","field":"处理办法","expected":"打开帮助页"}
```

字段核对直接读取文档或 PDF 文字层中形如 `处理办法: 打开帮助页` 的原文行，无需调用模型。
指定编号后，还可以核对行列关系明确的[原生 PDF 表格](pdf-tables.md)。
`citations` 中的 `quote` 对应证据原文内从 `quote_start` 到 `quote_end` 的 Unicode 字符，
含起点、不含终点。所选片段取值一致时返回 `consistent`，指定 `expected` 时返回 `matched`
或 `mismatch`。若返回 `conflict`，请分别引用存在分歧的原文。若返回 `insufficient`，
请查看 `missing_ids` 并说明所缺依据。结论只适用于本次选中的片段。

需要查看原始音画时，省略 `code`、`field` 和 `expected`，例如传入
`{"evidence_ids":["<视频证据编号>"],"question":"哪个指示灯在闪烁？"}`。
此功能默认关闭。管理员需要在读取索引的进程中配置[音画复核服务](perception.md)
并设置 `OMNIMIND_AGENT_MEDIA_REVIEW=1`。远程模式请配置 API 服务，本机直读模式请配置
MCP 子进程。启用后，复核服务会收到问题和所选图片、PDF 页面、音视频的采样内容。
返回 `observed` 时请结合 `reviewed` 中的采样位置引用答案，返回 `insufficient` 时请说明尚无法核实。

**带上文问题追问。** 例如用户省略了场馆名称，可向 `kb_search` 传入
`{"query":"入口在哪？","prior_questions":["附近有哪些博物馆？","枫叶美术馆在哪？"],"limit":5}`。
调用方按从早到晚的顺序选取 1 至 3 条用户问题。须先获准读取和转交这些问题，
且参与者、权限、集合都未改变。否则请用本轮问题重新查找。请勿传入助手答复、
工具输出或系统消息。服务每次都重新核验当前可读范围，无法根据文字确认作者或许可。

本轮和此前问题都不能为空。逐条去掉首尾空白后，先放本轮问题，
再按从近到远的顺序加入此前问题，用 `\n` 分隔，含换行最多 2,048 个字符。
仅可另传 `collection` 和 `limit`（1 至 10 条，默认 5）。传入 `null`、空数组、
`context_ids` 或其他选项均会被拒绝，即使其他选项取默认值也一样。

前两条优先保留本轮命中，再按合并问题的排名去重加入片段，最后用本轮剩余结果补齐。
每条命中保留原始引用，另附 `question_rank`（本轮排名）和 `history_rank`（合并问题排名）。
排名从 1 开始，未命中为 `null`。`limit` 为 1 或 2 时只检索本轮问题，
`history_rank` 为 `null`。此选项仅用于检索。远程 MCP 沿用需认证的
`/api/mcp/tools`。等价的 REST 接口 `POST /api/search/history` 返回列表，
两个排名在每条结果的 `scores` 中。

**限定上轮资料追问。** 向 `kb_search` 传入
`{"query":"北门入口","context_ids":["<平面图的 hit.id>","<指南的 hit.id>"],"limit":3}`。
每份资料选一个当前版本的证据 `id`，用 `document_id` 区分同名资料。查询会覆盖
所选版本的所有片段，因此可凭第一页的证据找到第二页。请引用新命中的 `id` 和位置。
查询文字不能为空，必须提供 1 至 6 个互不重复的非空证据编号，每个最长 128 个字符。
可另传 `collection`、`limit`（1 至 10 条，默认 5）和 `include_other_sources`，
请省略 `group_by` 等其他参数。
空数组、`null` 和同一来源的多个编号均无效。任一版本已过期、不可访问或不属于指定集合时，
整次请求失败。请重新确认当前引用，保留范围限制，避免自动扩大到全库检索。

如果追问可能涉及其他资料，可传入
`{"query":"门票价格","context_ids":["<指南的 hit.id>"],"include_other_sources":true}`。
此时会同时检索相同授权和集合范围内的其他资料。省略开关或传 `false` 时仅查选中来源。
开关仅接受布尔值，即便传 `false` 也需要有效的 `context_ids`。仅扩展查询会在每条命中中
附加 `context_rank`（所选来源内排名）和 `global_rank`（本次授权范围内排名），
从 1 开始，`null` 表示该路没有返回该片段。两路都命中时只展示一次。

**按 PDF 页查找。** 向 `kb_search` 传入
`{"query":"展馆平面图","group_by":"page","limit":3}`。查询文字不能为空，
可另设 `collection` 和 `limit`（1 至 10 页，默认 5），请省略 `modalities`、
`attachment_limit` 等其他筛选。同一 PDF 可命中多页，每页只返回一个真实片段。
用 `id` 调用 `kb_evidence` 核实原文或 `kb_preview` 查看页面，引用时注明页码和版本。
`page_ranks` 依次给出段落、整页词频、额外图文索引的排名，排名从 1 开始，
`null` 表示该项没有提供排名。`page_views_indexed` 为完成额外索引的页数，
`page_count` 为本次授权范围内可检索的总页数。额外索引覆盖全部页面后才参与排序。

**从全文查附件。** 调用 `kb_search` 并传入
`{"query":"石英展","limit":1,"attachment_limit":3}`，首段命中也能找到后文明确绑定的图片。
此模式需要非空文字查询，可另传 `collection`、`limit`（1 至 20 份文档，默认 5）
和取值为 `"document"` 的 `group_by`，请省略模态等其余筛选条件。所有命中共享 1 至 10 个附件名额。
`hits` 每份文档保留一条引用，`attachments` 排除已出现在 `hits` 中的文档，可能为空。
用 `seed_id` 找到命中片段，用 `binding.text_id` 核对实际引用的片段，两者可能不同。
`anchor_pos` 为从零起算的片段序号，`anchor_page` 为可用时的页码。`anchor_text`
最多保留 256 个 Unicode 码点，`anchor_truncated` 为真时可按下方方法核对完整范围。
省略 `attachment_limit` 时仍只返回 `hits`，兼容旧版服务。

**在原文与附件之间跳转。** 对文字或媒体片段的 `id` 调用 `kb_related`。
有明确关联时，结果中的 `binding.text_id` 指向原文片段，`binding.media_id`
指向媒体片段，两个方向返回同一份关联。用 `kb_evidence` 读取前者，按
`[binding.start, binding.end)` 取原文。范围从零开始，按 Unicode 码点计数，
包含起点、排除终点。例如“🏮北站的灯笼是红色。”的 `[1, 6)` 是“北站的灯笼”。
用 `kb_preview` 查看后者。媒体片段顶层的 `start` 和 `end` 仍以秒为单位。
没有 `binding` 时，仅凭相同标签不能确认附件关系。

**按文档找不同来源。** 向 `kb_search` 传入
`{"query":"投影仪安装","group_by":"document","limit":5}`，每份文档最多返回一条证据。
同名视频按 `document_id` 区分。查看画面或原文时使用该条证据的 `id`。
省略 `group_by` 或传入 `"evidence"` 时，同一文档可以返回多个片段。

**用一句话找候选时间段。** 向 `kb_search_moments` 传入
`{"query":"先看到闪电，然后听到雷声","max_gap":3,"limit":3}`。
查询最长 2,048 字符，可以用 `collection` 限定集合。默认返回 3 组，最多 5 组。
`max_gap` 表示相邻命中间的最大间隔，默认 3 秒，可设为 0 至 21,600 秒。
每组 `moments` 结果都包含文档编号、起止时间、相似度评分和 `segments`。
每个片段附独立证据编号和最多 256 字的摘录。请按片段的 `id` 逐一查看原文或预览。
相似度只用于筛选候选，不能据此断言事件确实发生。

可选的 `min_query_score` 接受 0 至 1 之间的有限数值，默认不设门限。省略或传入
`null` 时，客户端不会向旧服务发送此字段。设置后，系统比较完整查询在授权音视频中的
最高向量相似度与门限。若最高分低于门限，整次返回 `{"moments":[]}`。等于或高于
门限时，保留原有候选排序，不再用此门限逐条过滤片段。建议用当前编码器和资料库的
实际样例选取门限。分值不能解释为事件发生的概率。

**按先后顺序找片段。** 用 `kb_search_sequence` 传入
`{"first":"红灯亮起","then":"蓝灯亮起","max_gap":5}`。工具只配对同一录音或视频
当前版本中互不重叠的两个片段，默认返回 3 组，最多 5 组。对每组 `pairs` 结果，
分别用 `first.id` 和 `then.id` 调用 `kb_preview` 核实内容。两段各自保留原始起止时间。
`gap` 表示前段结束至后段开始的秒数。片段边界只能帮助定位，精确时刻需核对原始素材。

## Upgrading a shared service · 升级共享服务

Upgrade the server first. Validate the tools used by the current clients before updating each bridge. Run `omnimind --version` in the bridge's Python environment, then check the server's authenticated `GET /api/status`. The version in the MCP initialization message identifies the bridge process. Restart that process after upgrading it and list its tools again. A client left on 0.12.1 still lists ten tools. Upgrade it to use `kb_ticket`, `kb_policy`, `kb_quotes` and `kb_regions`.

To replay the older client's HTTP test, run the following from the current checkout in an environment with the development dependencies. Use the [v0.12.1 checkout](https://github.com/lamp-agent/omnimind/tree/v0.12.1) at the indicated sibling path. The current pytest configuration imports the new service. The older test starts its own stdio child with the earlier source directory. The loopback test creates a temporary library, exercises the old tool schemas and checks revocation within a running session.

~~~sh
python -m pytest -q -c pyproject.toml "../omnimind-v0.12.1/tests/test_mcp.py::test_mcp_stdio_round_trip[http]"
~~~

先升级共享服务，确认旧客户端仍能查资料、读引用和响应撤权，再分别升级桥接进程。通过 MCP 初始化看到的是本地桥接程序版本。共享服务版本请用有权限的账号查看 `GET /api/status`。0.12.1 的桥接程序仍然只显示原来的十个工具。要使用工单、制度、音视频原话和区域定位工具，需更新并重启桥接进程，再重新列出工具。
