# One library for desk chat, MCP and LampOS

[简体中文](#共用一份资料库) · [Server](server.md) · [MCP](mcp.md) · [LampOS](../integrations/lampos/README.md)

Publish a PDF once to tenant `helpdesk`, collection `published-manuals`. A desk user, an MCP client and a LampOS business Agent can cite the same passage. Each has a separate grant.

## Connect the three clients

1. **Desk.** In a private shell, run `omnimind grant helpdesk editor -c published-manuals --write`. Issue a separate read grant for each MCP host, for example `omnimind grant helpdesk codex -c published-manuals`. Combine the returned `access_file.tokens` entries in the `tokens` array of the file named by `OMNIMIND_ACCESS_FILE`. Keep each plaintext token private. [Start one service](deployment.md) with a persistent `OMNIMIND_HOME`. Open `/` with the editor token and select the collection.
2. **Codex, Claude or OpenClaw.** Register [`omnimind-mcp` over stdio](mcp.md) with `OMNIMIND_MCP_URL` set to the service origin, `OMNIMIND_MCP_TENANT=helpdesk` and `OMNIMIND_MCP_COLLECTIONS=published-manuals`. Supply the matching read token as `OMNIMIND_MCP_TOKEN`.
3. **LampOS.** Follow the [bridge setup](../integrations/lampos/README.md) to configure signed calls and register the extension. Map the business tenant, app, Agent, account and actual participant to the same knowledge scope. Grant `omnimind_search` and `omnimind_evidence` to `manual-expert`. The business backend keeps calling `/v1/agent-api/agents/manual-expert/messages`.

## Check a revision and revoke access

Upload a one-page PDF with “Maple gallery opens at 10:00.” Ask “When does Maple gallery open?” in each client. Compare the desk answer citation and `kb_search` hit (`id`) with the `omnimind_search` hit (`evidence_id`). Expect the same ID, page 1 and version 1.

Upload the PDF again with **11:00**, keeping the collection and source unchanged (the filename by default). New searches should cite version 2. Look up the saved ID with `kb_evidence` or `omnimind_evidence`. Expect 10:00 and `is_current=false`.

Atomically remove the MCP token record, then the LampOS grant, from their respective files. After each change, retry search and both saved IDs in the same sessions. Each revoked client should lose access on its next request. The editor should retain access. Prior conversation content remains.

## 共用一份资料库

将 PDF 上传到租户 `helpdesk` 的 `published-manuals` 集合。工作台对话、MCP 客户端和 LampOS 业务 Agent 各自授权，可以引用同一段原文。

1. **工作台。** 在私密终端用 `omnimind grant helpdesk editor -c published-manuals --write` 创建编辑授权。每个 MCP 客户端单独创建只读授权，例如 `omnimind grant helpdesk codex -c published-manuals`。将各次输出的 `access_file.tokens` 条目合并到 `OMNIMIND_ACCESS_FILE` 指向的文件的 `tokens` 数组，各自保管明文令牌。指定持久化的 `OMNIMIND_HOME`，[启动服务](deployment.md)，在根路径 `/` 输入编辑令牌并选择集合。
2. **Codex、Claude 或 OpenClaw。** 按 [MCP 指南](mcp.md) 将 `omnimind-mcp` 注册为 stdio 命令。`OMNIMIND_MCP_URL` 填服务地址，只含协议、主机和可选端口。设置 `OMNIMIND_MCP_TENANT=helpdesk` 和 `OMNIMIND_MCP_COLLECTIONS=published-manuals`，通过 `OMNIMIND_MCP_TOKEN` 注入对应的只读令牌。
3. **LampOS。** 按[接入指南](../integrations/lampos/README.zh-CN.md)配置签名调用并安装扩展，将业务租户、应用、Agent、账户和实际参与者映射到同一知识范围。给 `manual-expert` 授予 `omnimind_search` 和 `omnimind_evidence`，业务后端继续调用 `/v1/agent-api/agents/manual-expert/messages`。

### 验收修订和撤权

上传一页写有 “Maple gallery opens at 10:00.” 的 PDF，在三个入口分别问 “When does Maple gallery open?”。对照工作台回答引用、`kb_search` 命中的 `id` 和 `omnimind_search` 命中的 `evidence_id`。三者应指向相同证据，版本为 1，页码为 1。

把时间改成 **11:00** 后重新上传，保持集合和来源标识不变，来源默认取文件名。新检索应引用第 2 版。用 `kb_evidence` 或 `omnimind_evidence` 回查旧 ID，应看到 10:00 和 `is_current=false`。

先移除 MCP 令牌记录，再移除 LampOS 对应授权，每次均原子替换相应配置文件。每次变更后在原会话中重新检索并回查新旧 ID。已撤权入口的下一次请求应被拒绝，编辑者仍可读取。此前已返回的对话内容会保留。

## Local check / 本机验证

With development dependencies installed, run the [integration test](../tests/test_shared_library.py) from the checkout. It uses a temporary catalog, loopback HTTP and locally signed LampOS requests. It exercises the service interfaces without starting desktop clients or a LampOS runtime.

安装开发依赖后，从项目根目录运行[集成测试](../tests/test_shared_library.py)。测试使用临时资料库、本机回环 HTTP 和本地签名的 LampOS 请求，覆盖服务接口。真实客户端和 LampOS 业务部署需另行验收。

```sh
python -m pytest -q tests/test_shared_library.py
```
