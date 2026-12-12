# Read-only MCP for OmniMind

An MCP host starts `omnimind-mcp` as a child process. It speaks JSON-RPC over
stdin/stdout and exposes the same seven read-only tools in either mode. Choose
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

## Embedded mode

1. Install the project and index some material using the [quickstart](../README.md).
2. Locate the executable with `command -v omnimind-mcp` or
   `(Get-Command omnimind-mcp).Source` in PowerShell with the environment active.
3. Replace the sample paths, tenant, collection names and encoder below. Store
   the configuration on the machine that starts the child process.
4. Restart the client, then request `kb_collections`. Confirm the names and counts
   match the grant before asking a question.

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
the seven read tools. A process launched without these settings trusts its local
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
| `kb_search` | `{"query":"projector setup","modalities":["pdf","video"],"limit":5}` | Ranked evidence with a short excerpt |
| `kb_evidence` | `{"evidence_id":"<hit.id>"}` | Up to 4,000 more characters. Pass back `next_offset` as `offset` while present |
| `kb_preview` | `{"evidence_id":"<hit.id>","kind":"audio"}` | A short WAV clip or a JPEG image plus a citation |
| `kb_search_media` | `{"evidence_id":"<hit.id>","kind":"image","collection":"training"}` | Similar evidence using the preview as a query |
| `kb_search_sequence` | `{"first":"red light","then":"blue light","max_gap":5,"collection":"training"}` | Pairs of ordered audio or video windows with separate citations and a gap in seconds |
| `kb_related` | `{"evidence_id":"<hit.id>","limit":4}` | Adjacent passages and cross-document neighbors with shared terms. Verify every claim in the returned evidence. |

All tools return JSON text and MCP `structuredContent`. Each citation carries an
evidence `id`, `document_id`, title, version, collection, modality, page number
or time range where applicable. Time values are in seconds. To read a citation,
use its evidence `id` with `kb_evidence`. The server omits raw source paths and
free-form metadata. `score` measures ranking relevance.

`kb_search` and `kb_search_media` accept `collection`, `modalities` and `limit` (1–10, default 5).
Possible modalities are `text`, `pdf`, `image`, `video` and `audio`.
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

**本机直读索引。** 将以上本机示例中的可执行文件和数据目录换为客户端机器上的绝对路径。
三个客户端如需共用知识，使用同一目录和入库时相同的编码器。每个进程只能绑定一个租户，
必须显式列出允许访问的集合。不同业务权限请分开启动进程，修改启动配置后重启对应进程。
若要共用 HTTP 服务的权限设置，需要向 MCP 进程同时提供 `OMNIMIND_ACCESS_FILE` 和
`OMNIMIND_MCP_TOKEN`。每次调用时按当前令牌授权与启动配置的交集读取，撤销令牌后下次调用即被拒绝。

连接后先让客户端调用 `kb_collections`，确认只看到已授权的集合。再尝试提问
“检索投影仪安装说明和培训视频，列出手册页码、视频时间段和证据编号。资料不足时说明缺少什么。”
检索结果中的 `id` 可以继续查询原文、查看画面或收听短片段。用 `kb_related` 探索共享标签或相邻段落，回答前要核对原文。对视频使用
`{"kind":"audio"}` 可单独取音轨。图片最长边为 768 像素，声音最长 5 秒。
媒体相似度检索优先传入证据编号，工具不接受本地文件路径。客户端可能将检索结果提交给其模型服务，
授权前请核对集合内容与服务范围。

**按先后顺序找片段。** 用 `kb_search_sequence` 传入
`{"first":"红灯亮起","then":"蓝灯亮起","max_gap":5}`。工具只配对同一录音或视频
当前版本中互不重叠的两个片段，默认返回 3 组，最多 5 组。对每组 `pairs` 结果，
分别用 `first.id` 和 `then.id` 调用 `kb_preview` 核实内容。两段各自保留原始起止时间。
`gap` 表示前段结束至后段开始的秒数。片段边界只能帮助定位，精确时刻需核对原始素材。
