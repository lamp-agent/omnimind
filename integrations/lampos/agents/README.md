# 两个 Agent 共用一座知识库

[English](#two-agents-in-one-application) · [完整接入指南](../README.zh-CN.md) · [三种客户端共享资料](../../../docs/shared-library.md)

同一位用户在应用 `support` 中分别询问手册助手和服务助手。两个 Agent 都能查公开手册。手册助手还能看到维修备注，服务助手还能看到接待说明。资料只放在一个 OmniMind 实例里。业务系统继续通过 LampOS 的 Agent API 发消息。

| Agent ID | 可以读取 | 无权读取 |
| --- | --- | --- |
| `manual-expert` | `published-manuals`、`manuals-private` | `service-private` |
| `service-expert` | `published-manuals`、`service-private` | `manuals-private` |

### 接入步骤

1. 在 LampOS 的应用 `support` 中准备两个 Agent，在 OmniMind 租户 `helpdesk` 中按表分集合存放资料。样例中的账号和实际参与者都是 `customer-42`。复制本目录中的三个文件，按实际部署统一修改服务地址、应用和身份标识。给其他业务用户添加各自的授权。
2. 在知识库服务上按[配置说明](../README.zh-CN.md)设置 [bridge.example.json](bridge.example.json)、Runtime 公钥和签名配置。每条授权都绑定应用、Agent、账号和发言人。工具调用中的 `collection` 只能在授权范围内进一步筛选。
3. 将 [runtime.example.yaml](runtime.example.yaml) 中的两个目标合并到 Runtime。通过应用的管理接口 `POST /v1/agent-api/plugins/install?app_id=support` 安装本目录的 [lamp-extension.yaml](lamp-extension.yaml)，请求类型用 `application/yaml`，正文为清单原文。为两个 Agent 授予 `omnimind_lookup` 和 `omnimind_evidence`。
4. 业务后端向 `POST /v1/agent-api/agents/{agent_id}/messages` 提交原问题。分别给两个 Agent 建独立会话，让它们查编号 `ALD-77`，省略 `collection`，再按返回的 `evidence_id` 回查。向用户显示集合、版本和原文。不要把一个 Agent 已经读取的私有内容转发给另一个 Agent。

该示例扩展名为 `omnimind-lookup`，只有两项工具。它与完整扩展使用相同的工具名，一个应用选择其中一套。已安装完整扩展的应用可保留原有清单，按本例设置这两个端点及对应的知识库授权。需要[工单卡片](../../../docs/lampos-tickets.md)或[制度卡片](../../../docs/lampos-policies.md)时请用完整扩展，并显式授予相应工具。

### 本机核验

在 OmniMind 根目录运行以下命令，使用安装了当前版本的 Python。准备 [LampOS 源码](https://github.com/lamp-agent/lampos/tree/366ac20b255fabe5bb7c7596908f32ecfbc36987)、Go 工具链和已缓存的 Go 模块。替换 `../lampos` 为本机源码目录。

~~~sh
python -I -B integrations/lampos/smoke/agents.py --lamp ../lampos
~~~

检查使用临时签名和本地服务，读取本目录的三个文件。它为同一编号准备三份资料，核对两个 Agent 各自只能查到两条，公共证据 ID 一致，所有可见原文均可打开，指定对方私有集合或直接打开对方证据都会失败。该检查使用真实 Runtime 工具调用，跳过模型和业务账号。模型如何选择工具请用[业务验收](../acceptance/README.zh-CN.md)单独检查。

## Two Agents in one application

One account and participant, `customer-42`, can use two Agents in the `support` app. Store shared documents in `published-manuals` and each Agent's private records in its own collection as listed above. All three collections belong to the same `helpdesk` knowledge tenant.

1. Create the two Agents. Copy the three example files here and update the service origin, application and identities consistently. Follow the [bridge setup](../README.md) with this [grant file](bridge.example.json). Each grant identifies the app, Agent, user and participant.
2. Merge both [destinations](runtime.example.yaml) into Runtime. Install this directory's [two-tool extension](lamp-extension.yaml) through the authenticated plugin installation endpoint. Grant `omnimind_lookup` and `omnimind_evidence` to both Agents. The full extension exports the same names, so choose one manifest for the application. For tickets or policies, use the full manifest and enable those tools explicitly.
3. Use the Agent API with separate sessions. An unfiltered lookup searches both allowed collections. A collection filter can only narrow the scope. Keep private results in the originating conversation.

The command above runs an offline check using a matching OmniMind installation, the pinned LampOS checkout, a local Go toolchain and cached modules. The temporary gateway test invokes both signed tools as each Agent. It checks equality of the public reference, reads the private documents and tests denials for both direct references and explicit collection searches. Use the [Agent API evaluation](../acceptance/README.md) for model behavior.
