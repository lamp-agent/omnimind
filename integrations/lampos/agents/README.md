# 两个 Agent 共用一座知识库

[English](#two-agents-in-one-application) · [完整接入指南](../README.zh-CN.md) · [三种客户端共享资料](../../../docs/shared-library.md)

同一位用户在应用 `support` 中分别询问手册助手和服务助手。两个 Agent 都能查公开手册。手册助手还能看到维修备注，服务助手还能看到接待说明。资料只放在一个 OmniMind 实例里。业务系统继续通过 LampOS 的 Agent API 发消息。

| Agent ID | 可以读取 | 无权读取 |
| --- | --- | --- |
| `manual-expert` | `published-manuals`、`manuals-private` | `service-private` |
| `service-expert` | `published-manuals`、`service-private` | `manuals-private` |

### 接入步骤

1. 在独立的 LampOS 测试应用 `support` 中，把两个 ID 都加入应用的 `allowed_agent_ids`。使用静态配置时，修改 `tenant_apps` 中对应的应用。各端点也有一份名单，仅配置端点仍可能在创建 Agent 时收到 403。样例中的账号和实际参与者都是 `customer-42`。复制本目录中的三个文件，统一修改地址、应用和身份标识。
2. 在知识库服务上按[配置说明](../README.zh-CN.md)设置 [bridge.example.json](bridge.example.json)、Runtime 公钥和签名配置。每条授权都绑定应用、Agent、账号和发言人。工具调用中的 `collection` 只能在授权范围内进一步筛选。
3. 将 [runtime.example.yaml](runtime.example.yaml) 中的两个目标合并到 Runtime。通过应用的管理接口 `POST /v1/agent-api/plugins/install?app_id=support` 安装本目录的 [lamp-extension.yaml](lamp-extension.yaml)，请求类型用 `application/yaml`，正文为清单原文。为两个 Agent 授予 `omnimind_lookup` 和 `omnimind_evidence`。

该示例扩展名为 `omnimind-lookup`，只有两项工具。它与完整扩展使用相同的工具名，一个应用选择其中一套。已安装完整扩展的应用可保留原有清单，按本例设置这两个端点及对应的知识库授权。需要[按字幕署名查原话](../../../docs/moment-quotes.md#音视频原话定位)、[工单卡片](../../../docs/lampos-tickets.md)或[制度卡片](../../../docs/lampos-policies.md)时请用完整扩展，并显式授予相应工具。

### 准备三条资料

在 OmniMind 的 `helpdesk` 租户中，用有写入权限的工作台分别向以下三个集合上传 `guide.txt`。每份文件第一行都是 `ALD-77`，第二行按表填写。选择空的测试集合，便于核对结果。

| 集合 · Collection | 第二行 · Second line |
| --- | --- |
| `published-manuals` | `Desk: Public` |
| `manuals-private` | `Desk: Manuals` |
| `service-private` | `Desk: Service` |

### 业务后端示例

准备两个 `httpx.Client`，`base_url` 均指向 LampOS 的 `/v1/agent-api/`，使用后端保管的 `X-Lamp-App-Key`。在 `admin` 上将 `X-Lamp-User-ID` 和 `X-Lamp-Actor-ID` 设为发布者身份，在 `viewer` 上分别设为实际账号和参与者，本例均为 `customer-42`。在测试应用中按需创建两个公开可用的 Agent，已有的 ID 跳过创建。

```python
from uuid import uuid4

AGENTS = ("manual-expert", "service-expert")


def create_agent(admin, agent):
    if agent not in AGENTS:
        raise ValueError("Unknown Agent")
    response = admin.post(
        "agents",
        json={
            "agent_id": agent,
            "visibility": "PUBLIC",
            "archetype": "TASK_SPECIALIST",
            "version": {
                "system_prompt": (
                    "Use omnimind_lookup without a collection filter for the requested code. "
                    "Open each returned or supplied evidence_id with omnimind_evidence. "
                    "Label historical revisions. Cite the collection, "
                    "version, complete ID and exact quote. Report missing evidence."
                ),
                "harness_defaults": {
                    "max_recent_turns": 1,
                    "max_steps": 5,
                    "max_run_tool_calls": 4,
                },
            },
        },
    ).raise_for_status()
    if response.status_code != 201:
        raise ValueError("Expected a new Agent")


def new_message():
    return {
        "external_session_key": uuid4().hex,
        "external_message_id": uuid4().hex,
        "upsert_session": True,
        "topology": "GROUP",
        "text": "Look up ALD-77. Check each passage and quote the Desk line.",
    }


def ask(viewer, agent, message):
    if agent not in AGENTS:
        raise ValueError("Unknown Agent")
    response = viewer.post(f"agents/{agent}/messages", json=message).raise_for_status()
    receipt = response.json()
    if response.status_code != 202 or not isinstance(receipt, dict):
        raise ValueError("Expected an Agent API receipt")
    ids = (receipt.get("run_id"), receipt.get("session_id"))
    if receipt.get("duplicate") is not False or not all(ids):
        raise ValueError("Check the original submission")
    return receipt
```

1. 对 `AGENTS` 中每个尚未创建的 ID 调用一次 `create_agent(admin, agent)`。确认两项工具已安装。为每个 Agent 分别生成并保存 `message = new_message()`，然后保存 `receipt = ask(viewer, agent, message)`。提交超时或提示重复时，先核实原请求。
2. 202 只表示已受理。按[查询回执步骤](../README.zh-CN.md#提问并核对结果)，分别用 `run_id` 和 `session_id` 读取运行与事件。检查两个会话不同。手册助手应读到 Public 和 Manuals，服务助手应读到 Public 和 Service。两次 Public 的 `evidence_id` 应相同。对照工具记录核实版本和引文，私有内容只留在原会话。
3. 将公开手册的第二行改为 `Desk: Lobby`，保持集合和来源标识不变，重新上传并复查。两个 Agent 应看到共同的新编号。用 `omnimind_evidence` 打开保留的旧编号，应读到 Public 和 `is_current=false`。
4. 只停用手册助手时，从配置中移除它的 `grants` 条目，原子替换文件。复查新旧编号，只有服务助手能继续读取公开资料。若需为整个应用卸载本例扩展，用管理身份调用 `DELETE /v1/agent-api/plugins/omnimind-lookup?app_id=support`，再用 `GET /v1/agent-api/plugins?app_id=support` 核对。完整扩展的包名为 `omnimind`。

### 本机核验

在 OmniMind 根目录运行以下命令，使用安装了当前版本的 Python。准备 [LampOS 源码](https://github.com/lamp-agent/lampos/tree/366ac20b255fabe5bb7c7596908f32ecfbc36987)、Go 工具链和已缓存的 Go 模块。替换 `../lampos` 为本机源码目录。

~~~sh
python -I -B integrations/lampos/smoke/agents.py --lamp ../lampos
~~~

本机检查使用临时签名和本目录的三份资料。两个 Agent 查同一编号，分别能看到公共手册和自己的一份私有说明。程序检查两边的公共证据 ID 是否一致，逐条打开可见原文，并尝试指定对方的集合和直接读取对方的证据，两种访问都应被拒绝。

程序还会启动两个独立的临时 LampOS 网关，分别验收两套清单。

- 完整扩展安装九项工具。手册助手通过两个 Agent API 会话查询“林老师”和“林老师助教”分别在什么时候说了“请打开北门”。系统逐条回查字幕，核对保存的事件、版本和最终引文。两条原话分别位于 1.25–2.75 秒和 3.5–5 秒。署名来自字幕文件。程序还会把两个会话各自的六条事件交给[业务端回执读取器](../../../docs/lampos-quotes.md)，确认两张卡片都与原件一致。
- 双工具示例创建两个 Agent，通过 Agent API 发起六次独立会话。编辑者修订手册后，两个 Agent 都要能查到同一份新版，并用保存的旧引用读回原文。

两边都会卸载扩展并核对清单。检查使用真实 Gateway 和本地脚本给出的工具选择，无需业务账号。已在上方版本和 [`1f68c235`](https://github.com/lamp-agent/lampos/tree/1f68c2353e169680e4c6fc48c5c9a90bc23be3bc) 上跑通。模型如何选择工具请用[业务验收](../acceptance/README.zh-CN.md)单独检查。

## Two Agents in one application

One account and participant, `customer-42`, can use two Agents in the `support` app. Store shared documents in `published-manuals` and each Agent's private records in its own collection as listed above. All three collections belong to the same `helpdesk` knowledge tenant.

1. In a separate test app, add both IDs to the application's `allowed_agent_ids` under `tenant_apps` if using static configuration. The endpoint lists alone do not authorize Agent creation. Copy the three example files here and update the service origin, application and identities consistently. Follow the [bridge setup](../README.md) with this [grant file](bridge.example.json). Each grant identifies the app, Agent, user and participant.
2. Merge both [destinations](runtime.example.yaml) into Runtime. Install this directory's [two-tool extension](lamp-extension.yaml) through the authenticated plugin installation endpoint. Grant `omnimind_lookup` and `omnimind_evidence` to both Agents. The full extension exports the same names, so choose one manifest for the application. For timed quotes, tickets or policies, use the full manifest and enable those tools explicitly.
3. In the desk, upload one `guide.txt` per empty test collection. Start each file with `ALD-77` on the first line. Use the [second lines above](#准备三条资料) for the three collections.

Use the [Python example](#业务后端示例) with two server-side `httpx.Client` instances. Set both base URLs to the LampOS Agent API ending in `/v1/agent-api/` and supply `X-Lamp-App-Key`. Use the publisher's `X-Lamp-User-ID` and `X-Lamp-Actor-ID` on `admin`. Set these to the actual account and participant on `viewer`, both `customer-42` here.

1. Call `create_agent(admin, agent)` once per missing ID in `AGENTS`. This creates Agents visible to the test application's users. Check both tools are installed. For each Agent, save a fresh `message = new_message()` before submitting and keep the returned `receipt = ask(viewer, agent, message)`. Reconcile timeouts or duplicates before retrying.
2. HTTP 202 confirms acceptance. [Read the run and events](../README.md#ask-a-question-and-verify-the-response) using each receipt's `run_id` and `session_id`. Expect separate sessions. Verify Public and Manuals for the first Agent, Public and Service for the second. Compare the public evidence IDs for equality and check versions and quotes against tool records. Keep private results in their original conversations.
3. Change the public line to `Desk: Lobby` and upload it again under the same collection and source identifier. Both Agents should find the new public ID. Reopening the retained old ID with `omnimind_evidence` should show Public with `is_current=false`.
4. Remove only the manual assistant's grants and replace the configuration atomically. Only the service assistant should still be able to read both public revisions. To remove this package for the whole app, use the management identity to call `DELETE /v1/agent-api/plugins/omnimind-lookup?app_id=support` and verify with `GET /v1/agent-api/plugins?app_id=support`. The full package has a different ID, `omnimind`.

The [local check](#本机核验) works offline with a matching OmniMind installation, a LampOS checkout, Go and cached modules. It exercises both signed tools as each Agent, checks a shared reference and private notes, and verifies that both direct reads and explicit collection searches deny access to the other Agent’s notes.

The command also starts two independent LampOS gateways.

- The full nine-tool extension runs two Agent API sessions. The Agent searches for the same phrase under two different WebVTT labels, `林老师` and `林老师助教`. It reopens both citations. The saved tool events and final references must identify the two cues at 1.25–2.75 and 3.5–5 seconds in revision 2. The installed [business reader](../../../docs/lampos-quotes.md#show-a-verified-subtitle-in-a-lampos-app) must reproduce both source cards from the two six-event histories.
- The two-tool example creates two Agents and runs six separate Agent API sessions. Both Agents must find the same revision after a manual update and reopen the saved citation from the earlier version.

Both gateways verify extension removal. The command uses scripted tool choices and runs on both the pinned checkout and [`1f68c235`](https://github.com/lamp-agent/lampos/tree/1f68c2353e169680e4c6fc48c5c9a90bc23be3bc). Use the [Agent API evaluation](../acceptance/README.md) to measure model decisions.
