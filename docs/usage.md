# Shared service usage

[中文](#共享服务用量) · [HTTP](server.md) · [Shared library](shared-library.md) · [LampOS](../integrations/lampos/README.md)

A client can call `GET /api/usage` with its regular bearer token to see activity within its current grant. This request rechecks access and does not consume quota. In local mode the desktop and loopback requests share one scope. Use different subjects when issuing credentials for independent clients. Agents sharing the same authenticated tenant, subject, collections and write permission share an allowance and a view.

| Setting | Default | Effect per worker |
| --- | --- | --- |
| `OMNIMIND_REQUESTS_PER_MINUTE` | 0 | 1–60000 starts per grant over the preceding minute. The one-second buckets round expiration up by less than one second |
| `OMNIMIND_MAX_INFLIGHT` | 0 | 1–4096 simultaneous requests per grant |
| `OMNIMIND_AUDIT` | 0 | Set to 1 to emit one JSON event to standard error per tracked request |

Zero disables the corresponding option. Set options before starting `omnimind serve`. The desktop launcher uses its own isolated environment. At capacity the service responds with HTTP 429 and `Retry-After` in seconds. Authenticated requests consume a slot while the response is sent, including uploads and downloads. Failed validation and unavailable evidence can count toward the rate limit. Static files, API docs, and usage polling are excluded.

An HTTP-backed MCP client counts toward its bearer grant. The operation names include validated tools such as `mcp.kb_lookup`. A LampOS call has a separate allowance scoped by its verified application, agent, actor and knowledge grant. These identities and their events are distinct from HTTP bearer grants. Local command-line operations and embedded MCP clients open the data directory directly and do not enter this service.

## Counts and timing

- `calls` includes completed requests for the operation. `errors` counts responses with status 400 or higher, including `limited` (429). If dispatch did not resolve a route, the operation can be `GET unknown` or `POST unknown`.
- `evaluated` counts successful responses that can be checked for a result. `hits` counts nonempty retrievals, located quotes or regions, retrieved evidence, grounded answers, or a definite field decision including a mismatch. Conflicts and insufficient evidence do not count as definite answers. `hit_rate` is null when no responses qualified. A hit can be irrelevant. Use a labelled [evaluation](evaluation.md) to check correctness.
- `p50_ms` and `p95_ms` use nearest rank on the last 128 completed requests per operation. Timing includes authorization, worker scheduling and serving the response. `active` counts admitted calls in progress.
- Counts live in the worker process. Restarting clears them. Up to 1,024 active or recent scopes are retained. At capacity a new scope can replace one idle for at least 61 seconds. If none is eligible, new scopes receive 429 until a slot becomes available. For multiple workers, use separate gateway limits for the entire deployment.

## Following a citation

Record the response header `X-OmniMind-Request-Id` with a business request. With audit enabled, find that ID in events named `omnimind.request`. Each event records UTC time, the operation, status, elapsed milliseconds, result availability and up to eight pseudonymous evidence references. For the same worker and scope, a retrieval and a subsequent read of the same evidence share a reference. The scope and reference keys rotate on restart. Store the actual evidence ID and version on the caller side when a longer-lived citation is needed.

Audit events omit raw prompts, file paths, document content, account names, credentials and raw evidence IDs. Configure retention and access to standard error. Web-server and reverse-proxy access logs have separate settings.

## 共享服务用量

使用当前令牌请求 `GET /api/usage`，可以查看当前进程中本授权范围的调用次数、错误、限流、命中、活跃请求和延迟。给不同客户端签发令牌时，用不同的 subject 区分。租户、身份、可见集合和读写权限都相同的客户端会共享额度与统计。远程 MCP 使用 HTTP 授权，LampOS 另按经核验的应用、Agent、操作者和知识库授权计数。本地直连库的 CLI 和 MCP 不经过此服务。

服务启动前可设置 `OMNIMIND_REQUESTS_PER_MINUTE`、`OMNIMIND_MAX_INFLIGHT`，默认均为 0，表示关闭。超限时返回 429 和建议等待秒数。每个进程最多保留 1,024 组计数，满时优先回收已空闲至少 61 秒的范围。重启后清零。P50 和 P95 统计每项操作最近 128 次请求。命中只表示返回候选、定位成功或给出明确核验结论。要判断实际答得对不对，还需要带标注的问题。

开启 `OMNIMIND_AUDIT=1` 后，在业务请求中保留响应头 `X-OmniMind-Request-Id`，可在标准错误输出中找到对应事件。用同一进程、同一授权下的匿名引用标识可以关联检索和证据读取。每次最多记录 8 个标识，重启后变化。需要长期追踪的业务请自行留存真实证据编号和版本。审计事件省略原始问题、证据内容、路径和令牌，代理服务器和 Web 服务器的日志需分别配置。
