# 用本地模型验收 LampOS 业务 Agent

[English](README.md) · [LampOS 接入说明](../README.zh-CN.md) · [无需模型的跨语言联调](../README.zh-CN.md#跨语言联调)

这项测试按需运行。通过业务 Agent API 发起一轮对话，用户问题固定为以下内容。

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

## 看懂结果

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

网关在内存中运行 Agent API 的处理程序，创建合成业务 Agent，并仅安装清单中的
`omnimind_search` 和 `omnimind_evidence`。适配器只向模型展示这两个工具，
会合并开头的系统消息，将模型的一次完整回复通过一次回调交给 LampOS。
签名 HTTP 请求访问真实的临时 OmniMind 服务，使用两份合成文本、本地编码器、
临时身份和新生成的签名密钥。模型令牌不会传给知识服务。退出时关闭临时服务并清理资料库。

这项验收只覆盖有明确任务提示的单轮查证。通用准确率、流式响应、完整工具目录
和外部生产部署需要另行验证。
