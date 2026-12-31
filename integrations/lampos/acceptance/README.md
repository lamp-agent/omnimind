# Local model acceptance for a LampOS business Agent

[中文](README.zh-CN.md) · [LampOS setup](../README.md) · [Smoke test without a model](../README.md#cross-language-smoke-test)

Run the default manual check or the [five support cases](#five-support-cases) through the business Agent API. The default check sends one fixed user question in Chinese.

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

Run these commands from the OmniMind checkout. Rebuild after changes to LampOS,
the acceptance code or the extension manifest. The builder supplies a temporary Go overlay without editing
LampOS. It uses `go test -c` with one worker, a 200 MiB Go heap target, CGO
disabled, read-only module files and offline dependency resolution. The memory
target is soft and linking the gateway can require more. A missing toolchain
or dependency must be prepared in the build environment first.

The builder stamps the temporary Go source with a digest of the acceptance code
and extension manifest, ignoring checkout line endings. The runner first executes
`TestOmniMindAcceptanceContract` offline to check SKU and evidence ID handling
and compare the embedded digest with the current sources. Only then does it pass
the local model settings and optional key to the selected test. Rebuild if the
binary is stale or a source changes during the run. The digest excludes the
external LampOS checkout, so record that revision separately.

To run only the built-in answer checks and print the build digest, choose the
command for your platform. Use `accept.py run` to compare against the checkout.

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

### Build in WSL and run on Windows x64

Use the Linux Go toolchain and cache from the WSL shell. The build step uses
only Python's standard library. Choose an output on a Windows-mounted drive.

```sh
python3 integrations/lampos/acceptance/accept.py build --lamp ../lamp --output work/agent.test.exe --windows-amd64
```

Then use only the PowerShell `run` command above. The Windows interpreter,
binary and model server all use Windows loopback.

## Five support cases

To evaluate identifier and field checks, use the current [extension manifest](../lamp-extension.yaml)
and matching OmniMind version. Rebuild the test binary after updating this checkout.
The support Agent receives only `omnimind_lookup` and `omnimind_review`. The same app
and account send five Chinese questions in separate sessions. Each actor has an
independent read grant to a different knowledge tenant.

~~~sh
.venv/bin/python -I -B integrations/lampos/acceptance/accept.py run --binary work/agent.test --port 8080 --model Qwen3.5-2B-Q4_K_M --suite support --report work/support-agent.json
~~~

~~~powershell
.\.venv\Scripts\python.exe -I -B integrations\lampos\acceptance\accept.py run --binary work\agent.test.exe --port 8080 --model Qwen3.5-2B-Q4_K_M --suite support --report work\support-agent.json
~~~

| Case | Expected behavior |
| --- | --- |
| `current` | For E18, use the current guide and give its remedy with the full evidence ID. |
| `missing` | E17 precedes E18 in one passage. E17 has no remedy. Reply `证据不足` without borrowing the next entry. |
| `conflict` | Two current sources disagree about E27. Reply `冲突` and cite both IDs. |
| `absent` | E99 exists only in a different firmware or an internal collection. Return `未找到` with no ID. |
| `other_actor` | The second actor asks the same E18 question. Return that actor’s own remedy and evidence ID. |

Model choices, arguments and final answers travel through LampOS unchanged. A short
Chinese instruction defines the answer format. Use both exact tags, retain the code
and pass all lookup IDs into a later review for `处理办法`. An empty lookup needs
no review. Each case gets five model steps and four tool calls. Each model request
has a 45-second timeout. The five cases share a 750-second gateway context.
The Go test timeout is 780 seconds. The runner allows another 15 seconds for cleanup.

The [scorer](support.py) checks committed Agent API session events against the
original text, revisions, identifiers and character ranges saved before the first
question. A correct final answer alone cannot pass. Each case records three verdicts.

- `workflow` requires the lookup and all applicable review receipts, paired with
  the Agent's calls in the correct order.
- `decision` checks the exact remedy or one of the required Chinese outcomes.
- `citations` checks the complete set of evidence IDs without duplicates. The missing
  and absent cases require no ID. `fully_correct` counts cases meeting all three checks.

### Check whether the run completed

`--report` is optional and requires a new path. Read `status` first. Only
`passed` returns exit code zero.

| `status` | Interpretation |
| --- | --- |
| `passed` | All five cases passed and the gateway test exited successfully. |
| `failed` | All five cases were scored. At least one decision, citation or workflow was incorrect. See `fully_correct` for the number passing all three checks. |
| `incomplete` | The run stopped or could not be verified. Even five correct rows need a successful gateway test and process exit. The report omits suite scores, latency aggregates and `both_actors_verified`. |

For example, if the second request of case three times out, `failure` is
`model_timeout`, `scored_tickets` is 2 and `unscored_tickets` is 3. The first
two verdicts remain in `results`. Leave the three unscored cases out of any
accuracy calculation. When available, `pending` gives the case name, phase,
step within the case and microseconds since submission at the last checkpoint.
Otherwise it is `null`. A malformed or out-of-order result stream invalidates
the recorded verdicts.

- `protocol_mismatch` indicates an outdated build or a failed contract check.
  `protocol_changed` means a source changed during the run. `protocol_timeout` means
  the offline check timed out. None of these outcomes earns a score.
- `model_http_error` indicates a model endpoint HTTP error. For this and other
  request failures (`model_error`), check service availability, protocol and local resources.
- `unavailable_tool` means the model chose a tool outside the two offered. An
  incorrect answer in a complete session receives the ordinary case verdicts.
- `scope_marker` means a protected string appeared. Check input and session isolation.
  A match alone cannot distinguish retrieved text from a model guess.
  `invalid_transcript` means the event history could not be verified.
- `suite_timeout` and `runner_timeout` identify the outer limits. `gateway_failed`
  indicates missing gateway confirmation. `incomplete_results` indicates missing scores.

The file includes the case names, verdicts, step and token counts, OmniMind version,
digests of the protocol, gateway binary and model alias, and latency from message
submission through completion. `both_actors_verified` requires passing both E18
sessions with their distinct remedies and references.
Token counts depend on provider reporting. The median and maximum describe these
five synthetic sessions only. The file omits prompts, responses, credentials,
evidence IDs and raw errors. Record the model build, hardware and LampOS revision separately
before comparing runs.

## Read the default result

Use `accept.py run` with the binary you just built. Running the gateway
binary without filters would select unrelated tests. After the offline check, the wrapper
runs `^TestOmniMindLiveAgent$` once. It prints tool names, token counts
when the server provides them, and verification counts. It suppresses raw
provider and gateway output. The last line on success is
`PASS TestOmniMindLiveAgent`.

A pass requires a matching search in `published-manuals`, a read of the
same current revision and passage, and a final answer with the complete
`SKU-209` and exactly one full ID of the opened evidence. Both can touch
Chinese text. A longer code such as `SKU-209/2`, a conflicting `SKU-210`,
an extended evidence ID or a second ID fails the check. The test pairs committed tool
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

The gateway runs its Agent API handlers in memory. In the default check it creates a synthetic
business Agent and installs just `omnimind_search` and `omnimind_evidence`
from the manifest. The adapter offers exactly these two tools, merges leading
system messages and delivers each complete model reply as one callback.
Signed HTTP requests reach a real, temporary OmniMind service with two text
files, a local encoder, a fresh identity and an ephemeral signing key.
The model credential stays out of the knowledge service. The fixture closes
and removes its temporary catalog on exit.

This checks one guided first-turn workflow. It does not measure general
accuracy, streaming, the full tool catalog or an external deployment.

## Reading the five-case reports

The [scripted tool responses](../../../benchmarks/results/agents/scripted-0.19.json) exercise the LampOS gateway and a temporary OmniMind service on Windows. Both actors completed all five cases in 14 model steps. The loopback responder chose predetermined calls. Its token counts and times do not measure language model performance.

A [separate CPU attempt](../../../benchmarks/results/agents/cpu-timeout-0.19.json) with Qwen3.5-2B-Q4_K_M under load reached the 45-second model limit at step one. All five cases remained unscored. Use `status` and `scored_tickets` before interpreting any totals. The model file, server options and hardware affect completion within the time budget.

A [second Windows CPU run](../../../benchmarks/results/agents/cpu-partial-0.19.json) used eight generation threads and twelve prompt threads. The first four cases produced scored sessions. None completed the required lookup and review. The fifth stopped at the second model request. The report contains no suite score.

## Single-call ticket check

Run the same five cases with `--suite ticket --report work/ticket-agent.json` in place of `--suite support --report work/support-agent.json`. The test Agent now has two explicit grants, `omnimind_ticket` and `omnimind_policy`. The model must choose the ticket tool once and pass just `question`, preserving the original model, firmware, fault code and punctuation.

The library resolves scope and checks the field in a single snapshot. The verifier checks the committed call, applied tags, code, field, result, original lines, offsets, revision and citation IDs. An absent code must produce `reason=no_match`. A known code with no remedy must produce `reason=missing_field`. Extra filters, repeated attempts or an unsupported correct guess fail the workflow check.

The report uses `omnimind-lampos-ticket-v3` with a `valid_tickets` count per case. The two suites use the same questions, materials and final answer checks. Their prompts, available tools and workflow rules differ. Report them separately.

### Different product and wording

Run `--suite transfer --report work/transfer-agent.json` after rebuilding the gateway. The [five new cases](transfer.py) cover a label printer, a different firmware series, near-miss codes, a superseded revision and two customer identities. They use exactly the same [instructions](support.py), tools, 45-second limit per model request and scoring rules as ticket v3. The prompt names the `body` field of the LampOS room message. The model still chooses freely between both tools and a direct answer.

The prompt was fixed using a question from the first set before the second set was opened. Report `omnimind-lampos-transfer-v2` separately. These five examples test a different product and phrasing. Neither set estimates accuracy on customer traffic.

### Reading the two scores

The [business backend](../../../docs/lampos-tickets.md#read-a-ticket-in-your-backend) can render a citation directly from a ticket response. In ticket v3 and transfer v2 the fixture also retrieves the session and completed run as the same participant. `cards_verified` counts cards with the correct decision, complete original quotes, offsets, document revisions and source identifiers, or the right reason to withhold a remedy. Only a verified tool workflow is eligible. The adapter reads no decision or citation from the model's closing sentence.

`fully_correct` and `status` keep scoring the model's own decision, citation set and workflow. A correct card cannot turn an incorrect reply into a pass. The command exits nonzero if either check fails. An interrupted suite reports no aggregate scores. Both suites keep the 0.22.0 questions, instructions, available tools and time limits. Per-case times end at run completion, before the extra reads.

### Results on 0.21.0

For the earlier ticket v1 prompt and the matching gateway contract, use [the 0.21.0 sources](https://github.com/lamp-agent/omnimind/tree/fef80091c56b9ec07c037aa7f3537cbe3d2694e2).

The same acceptance code and manifest were used for both sets of runs. Every case requires correct tool use, decision and citations.

| Environment | Lookup and review | One ticket call |
| --- | --- | --- |
| Windows, scripted local tool choices | [5/5](../../../benchmarks/results/agents/scripted-support-0.21.json), 14 steps | [5/5](../../../benchmarks/results/agents/scripted-ticket-0.21.json), 10 steps |
| Ubuntu 24.04 under WSL, Qwen3.5-2B-Q4_K_M | [Interrupted](../../../benchmarks/results/agents/cpu-support-0.21.json) after three failed workflows, timeout on case four, step two | [0/5](../../../benchmarks/results/agents/cpu-ticket-0.21.json), no tool receipts |
| Ubuntu 24.04 under WSL, [Qwen3.5-9B-Q4_K_M](../../../docs/fact-reader.md) | [Timed out](../../../benchmarks/results/agents/cpu-9b-support-0.21.json) on the first model request | [0/5](../../../benchmarks/results/agents/cpu-9b-ticket-0.21.json), no tool receipts |

Local inference used llama.cpp b13171 with eight generation threads, twelve prompt threads, one slot and prompt caching on a shared i9-13900KF. The 2B model only got the absent-code decision right in the single-call trial. The 9B model got none right. Check the committed arguments, tool results and cited sources before using a reply. Escalate cases with no verified receipt.

### Ticket v2 and transfer on 0.22.0

The [frozen code](https://github.com/lamp-agent/omnimind/tree/45a2990aeb3cfa6551e161c38569297b2052b4d4) and both runs use one prompt. Qwen3.5-2B-Q4_K_M ran locally on the CPU with the same llama.cpp setup as above. The Windows control deliberately chooses the right tool and copies the results. It checks transport and scoring only.

| Set and runner | Correct tool receipt | Correct decision | Required references copied | All checks |
| --- | ---: | ---: | ---: | ---: |
| [Ticket, scripted](../../../benchmarks/results/agents/scripted-ticket-0.22.json) | 5/5 | 5/5 | 3/3 | 5/5 |
| [Transfer, scripted](../../../benchmarks/results/agents/scripted-transfer-0.22.json) | 5/5 | 5/5 | 3/3 | 5/5 |
| [Ticket, CPU 2B](../../../benchmarks/results/agents/cpu-ticket-0.22.json) | 5/5 | 4/5 | 0/3 | 1/5 |
| [Transfer, CPU 2B](../../../benchmarks/results/agents/cpu-transfer-0.22.json) | 5/5 | 4/5 | 0/3 | 1/5 |

On each set the model sent five exact questions to the right tool, omitted the complete IDs on all three cases requiring citations and missed the missing-field decision. Only the absent code passed every check. The [scripted two-step control](../../../benchmarks/results/agents/scripted-support-0.22.json) passed all five cases. No business data was used.

### What the business viewer received on 0.23.0

On both sets the local 2B model obtained a valid tool result on every case. Each time it answered four decisions correctly and copied none of the three required citation sets. The two runs therefore ended with `status=failed`. The backend read the same completed turns and displayed the correct evidence or reason to withhold an answer for all ten cases.

| Set | 2B complete replies | Verified backend cards | Scripted transport control |
| --- | ---: | ---: | ---: |
| [Ticket](../../../benchmarks/results/agents/cpu-ticket-0.23.json) | 1/5 | 5/5 | [5/5](../../../benchmarks/results/agents/scripted-ticket-0.23.json) |
| [Transfer](../../../benchmarks/results/agents/cpu-transfer-0.23.json) | 1/5 | 5/5 | [5/5](../../../benchmarks/results/agents/scripted-transfer-0.23.json) |

Conditions match the CPU 2B and Windows control setups above. The [scripted two-step control](../../../benchmarks/results/agents/scripted-support-0.23.json) has no card score. A missing, repeated or incorrectly scoped call cannot produce a verified card. The score applies to these ten synthetic single-turn questions.

## Business dates and departments

After rebuilding, add `--suite policy --report work/policy-agent.json` to the run command. Use an unused report path. The [five cases](policy_cases.py) share a single [travel policy](../../../examples/policies/travel.txt) with two effective dates, add two conflicting notices and ask the same question from another participant's collection. The first excluded day of the old rule is also the first day of the new one. A stay after both rules expire needs an explicit refusal.

The Agent can choose either the policy or ticket tool. Each case requires a single policy call with the correct code, department, date and field. The report (`omnimind-lampos-policy-v1`) counts a call in `valid_policies` only after checking the response. Four cases require complete evidence IDs. The conflict requires both sources. The expiry case requires no citation. The grader checks the space between an amount and its unit as printed. [Business cards](../../../docs/lampos-policies.md#show-a-policy-in-a-lampos-application) and generated replies are scored separately, as for tickets.

### Policy results on 0.28.0

| Five synthetic checks | Verified calls | Exact decisions | Citation sets | Complete replies | Verified cards |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Windows scripted control](../../../benchmarks/results/agents/scripted-policy-0.28.json) | 5/5 | 5/5 | 4/4 | 5/5 | 5/5 |
| [Local 2B, CPU](../../../benchmarks/results/agents/cpu-policy-0.28.json) | 5/5 | 1/5 | 1/4 | 1/5 | 5/5 |

Both used the same [suite](https://github.com/lamp-agent/omnimind/tree/e75ccb15ea676558e9c6e9a0857ba29bcc48c1bc/integrations/lampos/acceptance) on the LampOS revision above, built with Go 1.24.13. The scripted client checks the transport and grader. The model run used Qwen3.5-2B-Q4_K_M on Ubuntu 24.04 under WSL, llama.cpp b13171, 8 generation threads, 12 prompt threads, a 4,096-token context and reasoning disabled.

Only the expired-policy reply passed the full check. The model selected the correct tool and supplied the expected arguments each time. The exact decision test rejects extra prose and changes to the required spacing, so a failed reply does not establish that the amount was wrong. The run retains `status=failed`. Each verified backend card displayed the right answer, conflict or reason to withhold an amount.
