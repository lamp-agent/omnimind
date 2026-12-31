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

以下命令都从 OmniMind 仓库根目录执行。LampOS 版本或 Go 用例变化后需要重新构建。
构建器通过临时 Go overlay 加载用例，保留 LampOS 源码原样。它使用 `go test -c`、
单个编译任务、200 MiB 的 Go 内存软限制、禁用 CGO、只读模块文件和离线依赖解析。
链接网关时可能占用更多内存。若工具链或依赖缺失，请先在构建环境中准备好。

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

请使用当前的[六工具清单](../lamp-extension.yaml)和对应的 OmniMind 版本。更新代码后重新构建验收程序。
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

- `model_http_error` 和 `model_error` 分别表示模型接口返回 HTTP 错误和其他请求错误。可先检查模型服务是否就绪、调用协议及本地资源。
- `unavailable_tool` 表示模型选了未提供的工具。模型给出错误结论但会话完整时，按正常题目评分。
- `scope_marker` 表示发现受保护的字符串，需排查模型输入和会话隔离。仅凭字符串命中无法确定它来自资料还是模型生成。`invalid_transcript` 表示无法核对会话事件。
- `suite_timeout` 和 `runner_timeout` 分别指整组或启动器超时。`gateway_failed` 表示网关未确认成功。`incomplete_results` 表示缺少评分记录。

报告包含用例名、判定、步数、模型提供的词元数、OmniMind 版本、验收协议、网关程序与模型别名的摘要，以及从提交消息到执行完成的耗时。只有两个参与者的 E18 会话分别给出各自正确的处理办法和引用，且流程核对通过，`both_actors_verified` 才为真。中位数与最大值仅反映这五个合成会话。报告省略原始提问、回答、凭据、证据 ID 和原始错误消息。比较结果时请另行记录模型版本、硬件和 LampOS 提交。

## 看懂默认用例的结果

请通过 `accept.py run` 运行刚构建的程序。直接运行未指定过滤条件的网关测试程序会选中其他用例。
启动器只运行一次 `^TestOmniMindLiveAgent$`。输出包含所选工具、服务提供的词元用量和核对统计，
省略原始模型输出与网关日志。成功时最后一行为 `PASS TestOmniMindLiveAgent`。

通过验收需要在 `published-manuals` 中命中手册，再读取同一当前版本的原始片段，
最终回答同时包含正确的 SKU 和所读证据的完整编号。用例从 Agent API 会话事件中按调用编号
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
