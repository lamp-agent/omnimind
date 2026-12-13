# Local model acceptance for a LampOS business Agent

[中文](README.zh-CN.md) · [LampOS setup](../README.md) · [Smoke test without a model](../README.md#cross-language-smoke-test)

This opt-in test asks a model to find and verify one fact through the business
Agent API. It sends one fixed user question in Chinese.

> Maple 产品手册标注的当前 SKU 是什么？请打开原文核实，并引用证据编号。

The Agent prompt asks for a search by product name, a check of the original
passage, and a short answer with its full evidence ID. The model chooses the
tool and arguments on every step. The adapter passes through the model's
calls without filling in IDs, repairing arguments or forcing a function.

## Prerequisites

- Use a trusted OmniMind checkout with its original [manifest](../lamp-extension.yaml)
  and the matching package installed in a Python 3.11+ virtual environment.
  The runner starts the fixture with that same interpreter in isolated mode.
- Use a trusted LampOS checkout and a local Go toolchain with the module
  dependencies already in its cache. The target revision is
  `366ac20b255fabe5bb7c7596908f32ecfbc36987` (module Go 1.24.2).
  The test relies on `newRemoteAppFixture` in `gateway/business_tools_test.go`
  and internal event types. Other revisions may require an updated adapter.
- Start your own local model server and keep it running. It must accept
  non-streaming OpenAI-compatible Chat Completions at
  `http://127.0.0.1:<port>/v1/chat/completions` with native function calls
  and tool results. Use a local-only service with no forwarding. The test
  disables proxies and does not follow redirects. If the server requires a
  bearer token, supply a disposable one through `OMNIMIND_ACCEPTANCE_API_KEY`
  in the run environment. Leave it unset for an unauthenticated test server.
- The examples use the alias `Qwen3.5-2B-Q4_K_M` on port 8080. Replace both
  for your server. For comparable runs use a 4,096-token context, temperature
  0 and reasoning disabled on the server. Generation is capped at 224 tokens
  per step. A model that only writes function calls as prose will fail.

## Build and run

Run these commands from the OmniMind checkout. Build once per LampOS revision
or Go test change. The builder supplies a temporary Go overlay without editing
LampOS. It uses `go test -c` with one worker, a 200 MiB Go heap target, CGO
disabled, read-only module files and offline dependency resolution. The memory
target is soft and linking the gateway can require more. A missing toolchain
or dependency must be prepared in the build environment first.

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

### Build in WSL and run on Windows x64

Use the Linux Go toolchain and cache from the WSL shell. The build step uses
only Python's standard library. Choose an output on a Windows-mounted drive.

```sh
python3 integrations/lampos/acceptance/accept.py build --lamp ../lamp --output work/agent.test.exe --windows-amd64
```

Then use only the PowerShell `run` command above. The Windows interpreter,
binary and model server all use Windows loopback.

## Read the result

Use `accept.py run` with the binary you just built. Running the gateway
binary without filters would select unrelated tests. The wrapper selects
only `^TestOmniMindLiveAgent$`, once. It prints tool names, token counts
when the server provides them, and verification counts. It suppresses raw
provider and gateway output. The last line on success is
`PASS TestOmniMindLiveAgent`.

A pass requires a matching search in `published-manuals`, a read of the
same current revision and passage, and a final answer containing the correct
SKU and the exact ID of the opened evidence. The test pairs committed tool
calls and results by call ID in the Agent API session events. The second,
inaccessible manual has a different SKU. The check rejects that value in
model inputs or public events. The first prompt contains neither SKU.

`valid manual results` counts successful lookups and matching reads over
all attempted calls in this turn. A model can recover within five model
steps and four tool calls. Check `search`, `verified_reads`, `final_sku`
and `exact_citation` to locate a failure. An HTTP status at a model step
points to the local endpoint, authentication or request compatibility.
Each model request has a 45-second timeout. The Go test has a 180-second
timeout.

## Observed run

We built the Windows test executable with Go 1.24.13 under WSL using the LampOS commit above and OmniMind 0.9.0. A local llama.cpp server running Qwen3.5-2B-Q4_K_M handled three model requests. The model selected search, reopened the returned evidence and then answered. Both calls succeeded. The SKU and full evidence ID matched the authorized manual. This example checks one workflow and does not estimate accuracy on unrelated questions.

## Scope

The gateway runs its Agent API handlers in memory. It creates a synthetic
business Agent and installs just `omnimind_search` and `omnimind_evidence`
from the manifest. The adapter offers exactly these two tools, merges leading
system messages and delivers each complete model reply as one callback.
Signed HTTP requests reach a real, temporary OmniMind service with two text
files, a local encoder, a fresh identity and an ephemeral signing key.
The model credential stays out of the knowledge service. The fixture closes
and removes its temporary catalog on exit.

This checks one guided first-turn workflow. It does not measure general
accuracy, streaming, the full tool catalog or an external deployment.
