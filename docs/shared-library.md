# One library for desk chat, MCP and LampOS

[简体中文](#共用一份资料库) · [Server](server.md) · [MCP](mcp.md) · [LampOS](../integrations/lampos/README.md)

Publish a PDF once to tenant `helpdesk`, collection `published-manuals`. A desk user, an MCP client and a LampOS business Agent can cite the same passage. Each has a separate grant.

## Where the boundary belongs

```mermaid
flowchart LR
    Desk["Knowledge desk · Chat"] -->|HTTP| Service["OmniMind"]
    Hosts["Codex · Claude · OpenClaw"] -->|stdio| MCP["MCP bridge"]
    MCP -->|HTTP| Service
    App["Business app"] -->|Agent API| Agent["LampOS Agent"]
    Agent -->|Signed tools| Service
    Service --> Catalog["Authorized sources and versions"]
    Catalog --> Originals["Documents · Photos · Audio · Video"]
```

One service owns source revisions, indexing and evidence access. Business teams can change an Agent's instructions and assign a supported tool set. Operators control which collections it can read. A developer adding an Agent does not need a copy of the original files or a model key for the embedding service.

Keep the stable evidence ID in the answer along with the visible title, version, page or time range. When a reader opens the source, fetch it again under the reader's own grant. Expired access must not be replaced with the Agent owner's grant. Keep conversations and retrieved source material separate across users.

## Connect the three clients

**Already have a personal library?** Stop the personal launcher. If moving hosts, [back up and restore](recovery.md) first. Set `OMNIMIND_HOME` to the library's absolute path, keep the original encoder and set `OMNIMIND_TENANT` to the original tenant (default `local`). Run `omnimind status --require-existing` with the current CLI. Check `tenant`, `collections` and document counts. Use those names in grants, MCP settings and LampOS mappings. A grant does not move documents.

Each `omnimind grant` command prints a private token. Run it in a private shell without session logging and give the token only to its client. For the [English quickstart](../README.md#try-it-locally), a read grant would be `omnimind grant local codex -c exhibit`. The walkthrough below uses `helpdesk` and `published-manuals`.

1. **Desk.** Use `omnimind grant helpdesk editor -c published-manuals --write` for the editor. Issue a separate read grant for each MCP host, for example `omnimind grant helpdesk codex -c published-manuals`. Merge only the returned `access_file.tokens` entries into the `tokens` array of the [access file](server.md#identity-and-deployment). Set `OMNIMIND_HOME` and `OMNIMIND_ACCESS_FILE` to absolute paths. Start locally with `omnimind serve --require-existing` for an existing library or `omnimind serve` for a new one. For remote access, [configure HTTPS](deployment.md#https-behind-a-local-reverse-proxy). Open `/` with the editor token and select the collection.
2. **Codex, Claude or OpenClaw.** Register [`omnimind-mcp` over stdio](mcp.md) with `OMNIMIND_MCP_URL` set to the service origin, `OMNIMIND_MCP_TENANT=helpdesk` and `OMNIMIND_MCP_COLLECTIONS=published-manuals`. Supply the matching read token as `OMNIMIND_MCP_TOKEN`.
3. **LampOS.** Follow the [bridge setup](../integrations/lampos/README.md) to configure signed calls and register the extension. Map the business tenant, app, Agent, account and actual participant to the same knowledge scope. Grant `omnimind_search` and `omnimind_evidence` to `manual-expert`. The business backend keeps calling `/v1/agent-api/agents/manual-expert/messages`.

For fault codes, grant the LampOS Agent `omnimind_lookup` and `omnimind_review`. MCP has `kb_lookup` and `kb_review`. Send the same model and firmware tags in both calls. [Check the exact lines](evidence-review.md) and surface conflicts to the caller. A desk user or MCP client can [resolve one ticket](tickets.md) directly. For the same workflow on LampOS, explicitly grant `omnimind_ticket` and pass the original question. The optional `omnimind_policy` tool checks [policies](policies.md) by department and business date. Both require explicit grants in the caller's `tools` list. Assign a separate subject to each service to track [calls, latency and citations](usage.md). Keep the [query cache](query-cache.md) scoped to the service. Each client still needs a grant.

Before opening the chat client, [test its read grant](mcp.md#check-a-shared-connection) with `omnimind mcp-check --code E17 -c published-manuals`. Use a real code and collection. For an existing library, reopen a saved citation in each authorized client before resuming writes.

## Link a business answer to the desk

Use the browser-facing address configured by the operator and a verified ID from the tool response. A [desk link](workspace.md) opens the retained file or passage. The recipient's own access determines whether it opens. Copy the link from the details panel or build it from the same ID after checking the tool response.

~~~js
function deskCitation(desk, id) {
  const url = new URL(desk)
  if (!['http:', 'https:'].includes(url.protocol)) throw new Error('Expected a desk origin')
  if (typeof id !== 'string' || !/^[0-9a-f]{32}$/i.test(id)) throw new Error('Invalid ID')
  return url.origin + '/#cite=' + id.toLowerCase()
}
~~~

Use the `id` from a `kb_search` result or `evidence_id` from `omnimind_search`. Keep the desk address in application configuration. Leave credentials out of links. For an internal host running on loopback, share the ID with a user who already has a route to that service.

## Check a revision and revoke access

Upload a one-page PDF with “Maple gallery opens at 10:00.” Ask “When does Maple gallery open?” in each client. Compare the desk answer citation and `kb_search` hit (`id`) with the `omnimind_search` hit (`evidence_id`). Expect the same ID, page 1 and version 1.

Upload the PDF again with **11:00**, keeping the collection and source unchanged (the filename by default). New searches should cite version 2. Look up the saved ID with `kb_evidence` or `omnimind_evidence`. Expect 10:00 and `is_current=false`.

Atomically remove the MCP token record, then the LampOS grant, from their respective files. After each change, retry search and both saved IDs in the same sessions. Each revoked client should lose access on its next request. The editor should retain access. Prior conversation content remains.

## 共用一份资料库

业务方在 LampOS 创建 Agent，应用继续调用原有 Agent API。平台按工作需要给 Agent 开放只读工具，知识服务按实际参与者决定哪些集合可以读。内部知识库更新资料、切换模型或增加解析能力时，应用调用路径保持不变。

| 角色 | 由谁控制 | 建议做法 |
| --- | --- | --- |
| 资料维护者 | 工作台或受控导入进程 | 同一来源发布修订，核实旧引用仍可回看 |
| 业务开发者 | LampOS Agent 指令和应用 | 先开放检索和读取原文，需要定位视频时再增加时段工具 |
| 平台运营方 | 运行时扩展与知识服务 | 限定应用、Agent、账号、参与者和集合。独立撤销每个入口 |
| 资料使用者 | 自己的对话和引用 | 回看证据时按当前身份重新授权，保留标题、版本、页码或时间范围 |

业务 Agent 可以收到原文摘录和证据编号，默认不会获得原始媒体文件。不要把当前参与者的对话历史混入其他人的会话。若需要新增客户端，复用同一检索和证据接口，单独发放访问权限。

**已有个人库时**，先停掉个人启动器。换机器请先[备份并恢复](recovery.md#中文说明)。将 `OMNIMIND_HOME` 指向资料库的绝对路径，沿用原编码器，将 `OMNIMIND_TENANT` 设为原租户（默认为 `local`）。用新版命令行运行 `omnimind status --require-existing`，核对 `tenant`、`collections` 和文档数。授权、MCP 设置和 LampOS 映射都要使用实际租户和集合。授权不会迁移资料。

每次运行 `omnimind grant` 都会输出明文令牌。请在不记录输出的私密终端操作，只把令牌交给对应的客户端。[中文入门示例](../README.zh-CN.md#在本机运行)对应的只读授权是 `omnimind grant local codex -c 展览`。下面以租户 `helpdesk`、集合 `published-manuals` 为例。

1. **工作台。** 用 `omnimind grant helpdesk editor -c published-manuals --write` 创建编辑授权。给每个 MCP 客户端单独创建只读授权，例如 `omnimind grant helpdesk codex -c published-manuals`。只将各次输出中的 `access_file.tokens` 条目合并到[授权文件](server.md#identity-and-deployment)的 `tokens` 数组。将 `OMNIMIND_HOME` 和 `OMNIMIND_ACCESS_FILE` 设为绝对路径。本机打开已有库用 `omnimind serve --require-existing`，新建库用 `omnimind serve`。跨机器访问请[配置 HTTPS](deployment.md#https-behind-a-local-reverse-proxy)。在根路径 `/` 输入编辑令牌并选择集合。
2. **Codex、Claude 或 OpenClaw。** 按 [MCP 指南](mcp.md) 将 `omnimind-mcp` 注册为 stdio 命令。`OMNIMIND_MCP_URL` 填服务地址，只含协议、主机和可选端口。设置 `OMNIMIND_MCP_TENANT=helpdesk` 和 `OMNIMIND_MCP_COLLECTIONS=published-manuals`，通过 `OMNIMIND_MCP_TOKEN` 注入对应的只读令牌。
3. **LampOS。** 按[接入指南](../integrations/lampos/README.zh-CN.md)配置签名调用并安装扩展，将业务租户、应用、Agent、账户和实际参与者映射到同一知识范围。给 `manual-expert` 授予 `omnimind_search` 和 `omnimind_evidence`，业务后端继续调用 `/v1/agent-api/agents/manual-expert/messages`。

打开聊天客户端前，在配置了 MCP 桥接变量的终端运行 `omnimind mcp-check --code E17 -c published-manuals`，[核对授权与引用](mcp.md#中文接入要点)。请换成实际编号和集合。沿用原库时，恢复写入前用各个已授权客户端打开一条旧引用，核实原件和版本。

处理故障码时，LampOS 可授权 `omnimind_lookup` 和 `omnimind_review`。MCP 对应 `kb_lookup` 和 `kb_review`。两次请求都传入相同的型号和固件标签，遇到冲突就把不同原文交给业务方核对。[查看示例](evidence-review.md)。工作台和 MCP 还可以[直接核对一张工单](tickets.md)。在 LampOS 调用人的 `tools` 名单中明确加入 `omnimind_ticket` 后，传入原始问题即可使用同样的核对流程。按部门和业务日期查[制度](policies.md)需明确加入 `omnimind_policy`。为不同客户端分配独立身份后，可按授权范围查看[调用量、延迟和引用记录](usage.md)。

### 从业务页面打开引用

在工作台的原文详情里点「复制链接」，或使用上面的 `deskCitation`。第一个参数填业务方配置的工作台访问地址，第二个参数填 `kb_search` 命中项的 `id`，或 LampOS 的 `omnimind_search` 返回的 `evidence_id`。业务后端应当从工具结果或已经核对的回执取编号，网址由应用配置提供。

链接形如 `https://knowledge.example.org/#cite=<32 位编号>`，收件人需要自己有权查看原版本。如果后端通过本机端口连接，给同事分享时请换成他们能访问的工作台地址。若只需交换编号，也可以在侧栏「打开引用」中粘贴。

### 验收修订和撤权

上传一页写有 “Maple gallery opens at 10:00.” 的 PDF，在三个入口分别问 “When does Maple gallery open?”。对照工作台回答引用、`kb_search` 命中的 `id` 和 `omnimind_search` 命中的 `evidence_id`。三者应指向相同证据，版本为 1，页码为 1。

把时间改成 **11:00** 后重新上传，保持集合和来源标识不变，来源默认取文件名。新检索应引用第 2 版。用 `kb_evidence` 或 `omnimind_evidence` 回查旧 ID，应看到 10:00 和 `is_current=false`。

先移除 MCP 令牌记录，再移除 LampOS 对应授权，每次均原子替换相应配置文件。每次变更后在原会话中重新检索并回查新旧 ID。已撤权入口的下一次请求应被拒绝，编辑者仍可读取。此前已返回的对话内容会保留。

## Model-driven Agent check / 业务 Agent 验收

Follow the [optional Agent API test](../integrations/lampos/acceptance/README.md) to exercise a loopback model, a real gateway handler and two signed tools. Run this separately from the service test below. It checks one synthetic lookup with specific instructions to search and verify.

[本地模型验收](../integrations/lampos/acceptance/README.zh-CN.md)经过业务 Agent API、真实网关处理程序和签名的只读工具。用中文询问产品手册中的 SKU，模型需要先检索、再打开原文，最终同时给对 SKU 和完整证据编号。测试数据中的内部手册给出了另一个 SKU，当前账号看不到这份手册。它只验证一条固定业务流程。

## Shared service check / 共用服务联调

On a machine with a LampOS source checkout, run the [shared service check](../integrations/lampos/README.md#share-one-revision-across-three-mcp-sessions). It starts a temporary service, three installed `omnimind-mcp` processes and the signed LampOS tool client. It checks source revisions, private records, separate usage counters and revocation. All files and grants are synthetic. It requires no model or running desktop application.

有 LampOS 源码时，可以[运行共享联调](../integrations/lampos/README.zh-CN.md#三个-mcp-会话和-lampos-共用一个库)。三个独立的 MCP 进程和 LampOS 签名工具客户端接入同一临时服务，检查修订、权限隔离、独立用量统计和撤权。测试使用临时样例资料和授权，无需模型或桌面客户端。

The [two-Agent walkthrough](../integrations/lampos/agents/README.md) uses an actual LampOS Gateway. It creates two Agents, checks collection boundaries and follows a manual through an update across six independent Agent API sessions. A scripted provider selects the tools.

[双 Agent 操作示例](../integrations/lampos/agents/README.md)会启动真实的 LampOS Gateway，创建两个 Agent，验证各自能读取的集合，并通过六个独立的 Agent API 会话核对修订前后的手册。工具选择由脚本给出。

## Windows client checks · Windows 客户端实测

In a Windows test with OmniMind 0.43.0, an editor published two revisions of the same notice through the desk API. The opening time for `ALD-77` moved from 10:00 to 11:00. An internal notice with the same code said 08:00. Each of the three desktop clients had a separate read grant. We compared the actual evidence IDs on the service and in the tool responses.

| Client | Observed on this library |
| --- | --- |
| [Codex CLI](https://developers.openai.com/codex/app-server/) 0.180.0-alpha.5.1 | The app server listed 14 tools. A direct lookup found the current passage. Both published revisions reopened and the private ID was denied. |
| [Claude Code](https://code.claude.com/docs/en/mcp) 2.1.308 | With a local test provider, the CLI listed 14 tools and used `kb_lookup` and `kb_evidence` to open the same current passage. |
| [OpenClaw](https://docs.openclaw.ai/cli/mcp/registry) 2026.12.26 | The probe found 14 tools. The test Agent had two enabled. It found them using [Tool Search](https://docs.openclaw.ai/tools/tool-search), then called each through `dispatch_action`. |
| [LampOS Runtime](../integrations/lampos/README.md) | Signed lookup returned the same current ID. Both the 10:00 and the 11:00 passages reopened with their original versions. |

The Codex calls used the app server protocol. Claude Code and OpenClaw used scripted choices from a local provider. This checks the connection, permissions and revision handling independently of the model's ability to select the right tool. The shared-service example above works with three stdio clients without requiring native app installations.

在同一个测试库里，编辑者将 `ALD-77` 的开放时间从 10 点改成 11 点。内部集合里还有一份同编号的 8 点通知。三款客户端分别拿到独立的只读授权，和 LampOS 都查到了 11 点的同一条证据。Codex 和 LampOS 还回查了旧版。Codex 直接打开内部证据时被拒绝。

检查 OpenClaw 时请区分工具发现和实际调用。启用工具搜索后，模型可能只看到搜索、描述和调用入口。先搜索 `omnimind`，再按返回的工具 ID 调用。验收时还要核对服务端的用量记录和引用。这里的 Claude Code 和 OpenClaw 使用本地脚本指定工具选择，实际业务请另测模型判断。

## Local check / 本机验证

With development dependencies installed, run the [integration test](../tests/test_shared_library.py) from the checkout. It uses a temporary catalog, loopback HTTP and locally signed LampOS requests. It exercises the service interfaces without starting desktop clients or a LampOS runtime.

安装开发依赖后，从项目根目录运行[集成测试](../tests/test_shared_library.py)。测试使用临时资料库、本机回环 HTTP 和本地签名的 LampOS 请求，覆盖服务接口。真实客户端和 LampOS 业务部署需另行验收。

```sh
python -m pytest -q tests/test_shared_library.py
```
