# 用本地模型验收 LampOS 业务 Agent

[English](README.md) · [LampOS 接入说明](../README.zh-CN.md) · [无需模型的跨语言联调](../README.zh-CN.md#跨语言联调)

可以通过业务 Agent API 运行默认的手册核对，或选用[五个售后案例](#五个售后案例)。默认用例中用户问题如下。

> Maple 产品手册标注的当前 SKU 是什么？请打开原文核实，并引用证据编号。

Agent 提示词要求按产品名检索、打开原文核实，再简短回答并附上完整证据编号。
每轮由模型自行选择工具和参数。适配器不会替模型填写编号、修正参数或强制指定函数。

## 准备环境

- 使用可信的 OmniMind 源码和仓库原有的[扩展清单](../lamp-extension.yaml)，在 Python 3.11+
  虚拟环境中安装对应版本的 OmniMind。临时知识服务由同一个解释器以隔离模式启动。
- 准备可信的 LampOS 源码、本地 Go 工具链和已缓存的模块依赖。适配目标是
  `366ac20b255fabe5bb7c7596908f32ecfbc36987`，模块声明 Go 1.24.2。
  用例依赖 `gateway/business_tools_test.go` 中的 `newRemoteAppFixture` 和内部事件类型。
  其他版本可能需要调整适配器。
- 先启动自管的本地模型服务，保证它能在
  `http://127.0.0.1:<端口>/v1/chat/completions` 接收兼容 OpenAI 的非流式请求，
  支持原生函数调用和工具结果回传。请使用仅本机可用且不向外部转发的服务。
  测试禁用代理，不跟随重定向。服务要求鉴权时，仅在运行环境中通过
  `OMNIMIND_ACCEPTANCE_API_KEY` 提供一次性测试令牌。无需鉴权时请省略该变量。
- 示例模型名为 `Qwen3.5-2B-Q4_K_M`，端口为 8080。请替换成自己的模型别名和端口。
  若想对齐示例，可在服务端设置上下文长度 4,096 个词元、温度 0 并关闭推理模式。
  每步最多生成 224 个词元。只把函数调用写成普通文字的模型无法通过验收。

## 构建和运行

以下命令都从 OmniMind 仓库根目录执行。LampOS 版本、验收代码或扩展清单变化后，请重新构建。
构建器通过临时 Go overlay 加载用例，保留 LampOS 源码原样。它使用 `go test -c`、
单个编译任务、200 MiB 的 Go 内存软限制、禁用 CGO、只读模块文件和离线依赖解析。
链接网关时可能占用更多内存。若工具链或依赖缺失，请先在构建环境中准备好。

构建时，启动器会把验收代码和扩展清单的联合摘要写入临时 Go 源码。摘要忽略不同系统的换行符。
运行时，启动器先离线执行 `TestOmniMindAcceptanceContract`，核对 SKU、证据编号规则和程序摘要。
只有通过后才把本地模型地址、别名和可选令牌传给正式用例。
使用旧程序、无法确认版本或运行期间修改了验收代码时，请重新构建后再运行。
该摘要不包含外部 LampOS 源码，请另行记录 LampOS 版本。

只想检查程序内置的判定用例，可以从下列命令中任选适合当前系统的一条。输出中包含构建时的协议摘要。
需要让启动器将摘要与当前源码比对时，请使用 `accept.py run`。

```sh
./work/agent.test -test.run='^TestOmniMindAcceptanceContract$' -test.v -test.count=1
```

```powershell
.\work\agent.test.exe '-test.run=^TestOmniMindAcceptanceContract$' -test.v -test.count=1
```

### Linux

```sh
python3 integrations/lampos/acceptance/accept.py build --lamp ../lamp --output work/agent.test
.venv/bin/python -I -B integrations/lampos/acceptance/accept.py run --binary work/agent.test --port 8080 --model Qwen3.5-2B-Q4_K_M
```

### Windows PowerShell

```powershell
.\.venv\Scripts\python.exe -I -B integrations\lampos\acceptance\accept.py build --lamp ..\lamp --output work\agent.test.exe
.\.venv\Scripts\python.exe -I -B integrations\lampos\acceptance\accept.py run --binary work\agent.test.exe --port 8080 --model Qwen3.5-2B-Q4_K_M
```

### 在 WSL 编译，回到 64 位 Windows 运行

在 WSL 终端使用 Linux 的 Go 工具链和缓存。构建步骤只依赖 Python 标准库。
请选择 Windows 挂载盘中的输出路径。

```sh
python3 integrations/lampos/acceptance/accept.py build --lamp ../lamp --output work/agent.test.exe --windows-amd64
```

再回到 PowerShell，只执行上面的 `run` 命令。此时 Python 解释器、测试程序和模型服务
都使用 Windows 本机回环地址。

## 五个售后案例

请使用当前的[扩展清单](../lamp-extension.yaml)和对应的 OmniMind 版本。更新代码后重新构建验收程序。
这组案例只向 Agent 授予 `omnimind_lookup` 和 `omnimind_review`。同一个应用和账号通过五个独立会话提交中文问题，两名实际参与者分别获准读取不同知识租户的手册。

~~~sh
.venv/bin/python -I -B integrations/lampos/acceptance/accept.py run --binary work/agent.test --port 8080 --model Qwen3.5-2B-Q4_K_M --suite support --report work/support-agent.json
~~~

~~~powershell
.\.venv\Scripts\python.exe -I -B integrations\lampos\acceptance\accept.py run --binary work\agent.test.exe --port 8080 --model Qwen3.5-2B-Q4_K_M --suite support --report work\support-agent.json
~~~

| 用例 | 应得结果 |
| --- | --- |
| `current` | E18 取当前手册的处理办法，并附上完整证据编号。 |
| `missing` | 同一片段中，E17 缺少处理办法，下一条 E18 有办法。问 E17 只答“证据不足”。 |
| `conflict` | 两份当前资料对 E27 的处理办法不同。回答“冲突”并给出两个证据编号。 |
| `absent` | E99 只在其他固件或内部集合中出现。回答“未找到”，不附编号。 |
| `other_actor` | 第二名参与者也问 E18，应得到该参与者所属知识租户的处理办法和证据编号。 |

Agent 根据中文提示按指定格式作答。先查准确编号和两个标签，有结果时再沿用编号和标签，传入全部命中的证据 ID 核对“处理办法”。没有命中时无需核对。模型自行选择工具，系统保留原始参数和回答。每题最多五步推理、四次工具调用，每次模型请求限时 45 秒。网关给五题共用的运行上下文 750 秒，Go 测试进程限时 780 秒，启动器再预留 15 秒收尾。

[核对程序](support.py)在提问前记录入库原文、修订号和证据 ID，用这些信息核对 Agent API 会话事件中的工具请求、回执和字符位置。每题分别检查三项。

- `workflow` 要求先检索再按需核对，工具请求及其回执逐一对应。
- `decision` 检查是否准确给出原文处理办法或规定的中文结论。
- `citations` 检查全部证据编号，不能多引、漏引或重复。缺字段和未命中两题不能附带编号。三项都通过才计入 `fully_correct`。

### 判断一次运行是否完整

`--report` 要求新文件路径。拿到 JSON 后先读 `status`。只有 `passed` 时命令返回零。

| `status` | 如何解读 |
| --- | --- |
| `passed` | 五题全部通过，网关测试也成功退出。 |
| `failed` | 五题均已评分，至少一题答错、引用不完整或工具流程不符合要求。用 `fully_correct` 查看完整答对的题数。 |
| `incomplete` | 执行中断或结果无法核验。即使收到五行正确结果，缺少网关成功标记或进程异常退出也不能判为通过。报告省略整组得分、延迟分位数和 `both_actors_verified`。 |

例如，第三题第二次请求超时，`failure` 为 `model_timeout`，`scored_tickets` 为 2，
`unscored_tickets` 为 3。前两题的判定保留在 `results` 中。此时不能把剩下三题计为答错或答对。
`pending` 记录正在处理的题名、阶段、题内步数和最后一次记录时的累计微秒数。
没有可靠记录时该字段为 `null`。如果记录顺序或格式不可信，启动器会弃用这些判定。

- `protocol_mismatch` 表示验收程序与当前源码不匹配或内置检查失败。`protocol_changed` 表示运行期间源文件发生变化，`protocol_timeout` 表示离线检查超时。三种情况都不会计分。
- `model_http_error` 和 `model_error` 分别表示模型接口返回 HTTP 错误和其他请求错误。可先检查模型服务是否就绪、调用协议及本地资源。
- `unavailable_tool` 表示模型选了未提供的工具。模型给出错误结论但会话完整时，按正常题目评分。
- `scope_marker` 表示发现受保护的字符串，需排查模型输入和会话隔离。仅凭字符串命中无法确定它来自资料还是模型生成。`invalid_transcript` 表示无法核对会话事件。
- `suite_timeout` 和 `runner_timeout` 分别指整组或启动器超时。`gateway_failed` 表示网关未确认成功。`incomplete_results` 表示缺少评分记录。

报告包含用例名、判定、步数、模型提供的词元数、OmniMind 版本、验收协议、网关程序与模型别名的摘要，以及从提交消息到执行完成的耗时。只有两个参与者的 E18 会话分别给出各自正确的处理办法和引用，且流程核对通过，`both_actors_verified` 才为真。中位数与最大值仅反映这五个合成会话。报告省略原始提问、回答、凭据、证据 ID 和原始错误消息。比较结果时请另行记录模型版本、硬件和 LampOS 提交。

## 看懂默认用例的结果

请通过 `accept.py run` 运行刚构建的程序。直接运行未指定过滤条件的网关测试程序会选中其他用例。
离线检查通过后，启动器运行一次 `^TestOmniMindLiveAgent$`。输出包含所选工具、服务提供的词元用量和核对统计，
省略原始模型输出与网关日志。成功时最后一行为 `PASS TestOmniMindLiveAgent`。

通过验收需要在 `published-manuals` 中命中手册，再读取同一当前版本的原始片段，
最终回答必须写出完整的 `SKU-209` 和唯一一个已读取的完整证据编号。编号两边可以直接接中文。
`SKU-209/2`、同时列出 `SKU-210`、给证据编号追加字符或附带另一个编号，都会导致验收失败。
用例从 Agent API 会话事件中按调用编号
配对已记录的工具请求与结果。另一份无权读取的手册含有不同 SKU，若该值出现在模型输入
或公开事件中，验收失败。首轮提示中不含这两个 SKU。

`valid manual results` 表示本轮所有调用中，成功检索手册或核实原文的次数占比。
模型最多可用五步推理和四次工具调用完成任务，允许在预算内自行纠错。
可按 `search`、`verified_reads`、`final_sku`、`exact_citation` 依次定位失败环节。
若模型步骤返回 HTTP 错误，请检查本机端口、鉴权和请求兼容性。
每次模型请求限时 45 秒，Go 用例限时 180 秒。

## 一次实测

在上述 LampOS 提交、OmniMind 0.9.0 和 Qwen3.5-2B-Q4_K_M 上，我们用 WSL 中的 Go 1.24.13 构建 Windows 测试程序。模型通过本机 llama.cpp 服务处理了三次请求。它先选择检索，再使用返回的编号读取原文，最后回答。两次工具调用均成功，最终 SKU 与完整证据编号均符合已授权原件。这个结果只说明同一份合成手册可以按预期查阅，不能用来估算其他问题的正确率。

## 验收范围

网关在内存中运行 Agent API 的处理程序。默认用例会创建合成业务 Agent，并仅安装清单中的
`omnimind_search` 和 `omnimind_evidence`。适配器只向模型展示这两个工具，
会合并开头的系统消息，将模型的一次完整回复通过一次回调交给 LampOS。
签名 HTTP 请求访问真实的临时 OmniMind 服务，使用两份合成文本、本地编码器、
临时身份和新生成的签名密钥。模型令牌不会传给知识服务。退出时关闭临时服务并清理资料库。

这项验收只覆盖有明确任务提示的单轮查证。通用准确率、流式响应、完整工具目录
和外部生产部署需要另行验证。

## 怎样读五题报告

[预设工具调用的联调](../../../benchmarks/results/agents/scripted-0.19.json)在 Windows 上运行 LampOS 网关、两个调用身份及临时 OmniMind 服务，14 个模型步骤完成五个场景。回复内容由本地程序预设，只用于核对工具、授权、证据和评分流程。

[另一次 CPU 推理](../../../benchmarks/results/agents/cpu-timeout-0.19.json)在有其他任务的机器上运行 Qwen3.5-2B-Q4_K_M，第一题的首次模型调用触及 45 秒上限，五道题均未评分。读取整组指标前，先看 `status` 和 `scored_tickets`。

Windows 上[改用 8 个解码线程和 12 个提示处理线程的 CPU 记录](../../../benchmarks/results/agents/cpu-partial-0.19.json)保留了前四题的评分。四题都没有完成符合要求的查找和复核，第五题在第二次模型请求时超时。这次没有整组成绩。

## 一次核对工单

使用同一批五道题，改为给这个 Agent 授予 `omnimind_ticket` 和 `omnimind_policy`。后者用于检验工具选择。将上文的 `--suite support --report work/support-agent.json` 换成 `--suite ticket --report work/ticket-agent.json`，其余参数不变。

模型要选中一次 `omnimind_ticket`。只传 `question`，完整保留用户给出的型号、固件、故障码和标点。知识库在同一快照中完成查找和字段核对。程序核验真实回执中的编号、适用标签、字段、状态、原文位置、新旧版本和证据 ID，同时核对最终回答。找不到编号时必须是 `reason=no_match`，查到编号但缺少字段时必须是 `reason=missing_field`。擅自加上过滤条件、重复调用或只猜对了结论均无法通过。

报告的 `protocol` 为 `omnimind-lampos-ticket-v3`，逐题列出 `valid_tickets`。题面、资料和答案判定与两阶段方案相同。工具集、提示词和调用要求不同，两份报告请分开阅读。

### 换一个产品和问法

重新构建网关后，用 `--suite transfer --report work/transfer-agent.json` 单独验证[另五道题](transfer.py)。这组题改用标签打印机，涉及不同的固件、相近的编号、已替换的手册和两个客户身份。两组都用[同一版中文提示词](support.py)，只提供同样的两个工具，每次模型请求限时 45 秒，评分规则相同。提示词说明了 LampOS 群聊消息的用户原话位于 `body`。模型依然可以自己选工具或直接作答。

提示词只用第一组的开发题调整，固定后才打开第二组题。新题的报告名为 `omnimind-lampos-transfer-v2`。请分组看结果。这些合成题可以检验换产品和问法后的表现，无法估算真实客服工单的通过率。

### 模型回答和业务端展示分别计分

[业务后端](../../../docs/lampos-tickets.md)可以从工单回执直接取得引用。`ticket-v3` 和 `transfer-v2` 在运行完成后用同一参与者身份读取会话和运行记录。只有通过工具流程核验的题才会检查业务端展示。`cards_verified` 要求结论、完整引文、原文位置、资料版本和编号都正确。无法提供处理办法时，必须给出正确的原因。展示时不会从模型最后一句抄写任何结论或引用。

`fully_correct` 和 `status` 仍按模型自己给出的结论、引用和工具调用评分。即使后端展示正确，模型漏掉引用仍然不通过。两项中任一项失败，命令都会返回非零退出码。中断时不计算整组得分。问题、提示词、可选工具和时限沿用 0.22.0。每题耗时统计到运行结束，不含随后读取回执的时间。

### 0.21.0 的结果

复现初版 `ticket-v1` 提示词和网关，请使用 [0.21.0 的代码](https://github.com/lamp-agent/omnimind/tree/fef80091c56b9ec07c037aa7f3537cbe3d2694e2)。

在同一份工具清单和验收协议下，分别使用固定回复和本地推理。五道合成题中，每道题都需要同时通过工具流程、结论和完整引用三项检查。

| 运行条件 | 两阶段查找与复核 | 一次核对 |
| --- | --- | --- |
| Windows，本地预设工具调用 | [5/5](../../../benchmarks/results/agents/scripted-support-0.21.json)，14 步 | [5/5](../../../benchmarks/results/agents/scripted-ticket-0.21.json)，10 步 |
| Ubuntu 24.04（WSL），Qwen3.5-2B-Q4_K_M | [中断](../../../benchmarks/results/agents/cpu-support-0.21.json)，前三题流程均失败，第四题第二步超时 | [0/5](../../../benchmarks/results/agents/cpu-ticket-0.21.json)，五题都没有工具回执 |
| Ubuntu 24.04（WSL），[Qwen3.5-9B-Q4_K_M](../../../docs/fact-reader.md) | [首题第一步超时](../../../benchmarks/results/agents/cpu-9b-support-0.21.json)，无已评分工单 | [0/5](../../../benchmarks/results/agents/cpu-9b-ticket-0.21.json)，五题都没有工具回执 |

真实推理使用本地 llama.cpp b13171，解码 8 线程，处理提示 12 线程，单槽位，开启提示缓存。共享的 i9-13900KF 同时有其他任务。单次核对中，2B 只答对了“没有这个编号”的结论，9B 五个结论均未答对。业务方应在会话事件中核实调用参数、工具回执和引用。没有成功回执时，保留工单交给人工处理。

### 0.22.0 的新旧两组工单

两组都用[同一份代码](https://github.com/lamp-agent/omnimind/tree/45a2990aeb3cfa6551e161c38569297b2052b4d4)和同一段提示词。Qwen3.5-2B-Q4_K_M 沿用上文的本地 CPU 配置。Windows 上的固定回复会按预设流程调用工具并照抄结果，只用于检验网关和评分程序。

| 题组和运行方式 | 工具回执正确 | 结论正确 | 完整引用 | 全部通过 |
| --- | ---: | ---: | ---: | ---: |
| [开发题，固定回复](../../../benchmarks/results/agents/scripted-ticket-0.22.json) | 5/5 | 5/5 | 3/3 | 5/5 |
| [新题，固定回复](../../../benchmarks/results/agents/scripted-transfer-0.22.json) | 5/5 | 5/5 | 3/3 | 5/5 |
| [开发题，CPU 2B](../../../benchmarks/results/agents/cpu-ticket-0.22.json) | 5/5 | 4/5 | 0/3 | 1/5 |
| [新题，CPU 2B](../../../benchmarks/results/agents/cpu-transfer-0.22.json) | 5/5 | 4/5 | 0/3 | 1/5 |

模型在两组里都把五个问题原样传给了正确的工具。三道需要引用的题均漏了完整编号，已找到故障码但缺少处理办法的题也答错了。每组只有“没有这个编号”通过全部检查。[两阶段固定回复](../../../benchmarks/results/agents/scripted-support-0.22.json)为 5/5。全部试验使用合成资料。

### 0.23.0 业务端看到了什么

本地 2B 模型在每组都拿到五份有效回执，四个结论正确，三道需要引用的题均未附完整编号。两轮模型验收结果都是 `status=failed`。业务端读取这十次运行的同一批会话，十次均显示了正确的证据或拒答原因。

| 题组 | 2B 模型完整回答 | 业务端展示正确 | 固定回复对照 |
| --- | ---: | ---: | ---: |
| [开发题](../../../benchmarks/results/agents/cpu-ticket-0.23.json) | 1/5 | 5/5 | [5/5](../../../benchmarks/results/agents/scripted-ticket-0.23.json) |
| [标签打印机新题](../../../benchmarks/results/agents/cpu-transfer-0.23.json) | 1/5 | 5/5 | [5/5](../../../benchmarks/results/agents/scripted-transfer-0.23.json) |

沿用上一组本地 CPU 2B 与 Windows 固定回复配置。[两阶段固定回复](../../../benchmarks/results/agents/scripted-support-0.23.json)没有业务端展示分数。工具未调用、重复调用或调用范围不对时，无法通过回执核验。以上结果只覆盖十道单轮合成题。

## 按业务日期和部门核对制度

重新构建后，给运行命令加上 `--suite policy --report work/policy-agent.json`。报告路径请选一个新文件。[五道题](policy_cases.py)覆盖[同一份差旅制度](../../../examples/policies/travel.txt)切换前后、两个通知互相冲突、两条规则均已过期和另一位参与者询问相同问题。旧条款的失效日就是新条款的首日。过期后没有适用条款，应明确回答证据不足。

模型可以选择工单或制度工具。每题只能调用一次制度工具，准确传入编号、部门、日期和字段。报告 `omnimind-lampos-policy-v1` 的 `valid_policies` 只统计核对过返回内容的调用。四题需要完整证据编号，冲突题须列出双方。过期题不引用。金额与单位间应保留原文中的空格。和工单一样，[业务端展示](../../../docs/lampos-policies.md)与模型答复分别计分。

### 0.28.0 制度核对结果

| 五道合成题 | 工具调用通过 | 结论原样匹配 | 引用完整 | 回复全部通过 | 业务端核验通过 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Windows 固定回复](../../../benchmarks/results/agents/scripted-policy-0.28.json) | 5/5 | 5/5 | 4/4 | 5/5 | 5/5 |
| [本地 2B，CPU](../../../benchmarks/results/agents/cpu-policy-0.28.json) | 5/5 | 1/5 | 1/4 | 1/5 | 5/5 |

两边使用[同一组题和程序](https://github.com/lamp-agent/omnimind/tree/e75ccb15ea676558e9c6e9a0857ba29bcc48c1bc/integrations/lampos/acceptance)，用 Go 1.24.13 在上面的 LampOS 版本构建。固定回复检验接入和计分流程。真实模型为 Qwen3.5-2B-Q4_K_M，运行在 WSL 里的 Ubuntu 24.04，使用 llama.cpp b13171，生成 8 线程，提示词处理 12 线程，4,096 个词元上下文，关闭推理模式。

模型五次均选对工具并准确传入参数，最终回复只有过期题完全通过。多余的解释、金额与单位之间缺空格也会影响结论得分，不能据此推断其余四题都报错了金额。报告保留 `status=failed`。业务端按真实工具回执核对后，五题都展示了正确的金额、冲突或无法提供金额的原因。
