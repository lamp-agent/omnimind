# LampOS × OmniMind

[简体中文](README.zh-CN.md)

Give a business Agent access to selected knowledge collections while keeping the existing LampOS Agent API. The runtime extension (version 1.2.0) exposes three read-only HTTP tools. Installation only changes the tool catalog. The knowledge service independently checks every request, including evidence lookups.

| Tool | Input | Response |
| --- | --- | --- |
| `omnimind_search` | `query`, `evidence_id` for similarity, or both, with optional `collection`, `modalities`, `limit` (1–10, default 5) | `hits` with evidence IDs, titles, versions, collections, modalities, page numbers or time spans and up to 450 characters of text |
| `omnimind_evidence` | `evidence_id` from an authorized hit and optional `offset` | `evidence` with up to 6,000 characters, a `truncated` flag and `next_offset` for continuation |
| `omnimind_sequence` | Two distinct event descriptions `first` and `then`. Optional `collection`, `max_gap` in seconds (0–21,600, default 60), `limit` (1–5, default 3) | `pairs` with two evidence excerpts under `first` and `then`, the `gap` in seconds and a ranking `score` |

For example, the smoke fixture accepts `{"first":"red","then":"blue","max_gap":0.5}`. Both windows belong to the same current audio or video revision. The gap runs from the end of the first window to the start of the second. The service returns at most one pair per revision. Cite both `evidence_id` values and their `start_seconds` and `end_seconds`. Use `omnimind_evidence` to expand either excerpt beyond 450 characters. Empty results mean the retriever found no qualifying pair. Events within one window or overlapping windows cannot form a pair.

Each hit and expanded evidence response includes `version`, `is_current` and `retired_at`. Search returns the current revision. A saved reference still resolves to the version that was cited. If `is_current` is false, identify it as historical and search again for current guidance.

These tools search indexed media by text or an authorized reference segment and return citable segments. A video can have a useful time range but no transcript. Audio descriptions, OCR, and cross-modal relevance depend on the configured enrichment and encoder. The bridge accepts no filesystem paths, arbitrary URLs, writes or uploads. Source paths, unfiltered metadata, and original bytes stay out of tool responses.

## 1. Choose a knowledge grant

The examples use business app `support`, Agent `manual-expert`, account `customer-42` and a human participant of the same ID. Have the operator load a test manual into tenant `helpdesk`, collection `published-manuals`. Use synthetic material and a private test conversation.

For a reproducible local example, run these commands from the OmniMind checkout in a clean development shell with its virtual environment active. Give the server the same absolute `OMNIMIND_HOME` and encoder. In PowerShell set the variables with `$env:OMNIMIND_HOME = Join-Path $PWD ".omnimind-lamp-demo"` and `$env:OMNIMIND_TENANT = "helpdesk"`.

```sh
export OMNIMIND_HOME="$PWD/.omnimind-lamp-demo"
export OMNIMIND_TENANT=helpdesk
omnimind ingest examples/library/field-guide.md -c published-manuals
omnimind search "Tide sound exhibit" -c published-manuals
```

The field guide places the exhibit in the North Hall on level two. Check `omnimind status` for tenant `helpdesk`. With `OMNIMIND_ACCESS_FILE` set, the CLI uses the grant for `OMNIMIND_TOKEN` instead of the tenant environment variable. Use an authorized ingest process with write access to that collection. The read-only bridge never needs this token.

Copy [bridge.example.json](bridge.example.json) outside the checkout, for example to `/etc/omnimind/lamp.json`. Adjust each grant to the real deployment. A grant must match all six identities exactly. Multiple distinct people need separate grants.

| LampOS field | Meaning |
| --- | --- |
| `tenant_id`, `app_id` | Business tenant `app.<app_id>` and authorized app |
| `agent_id` | Agent granted access |
| `user_id` | Account that owns the conversation |
| `actor_id`, `actor_type` | Actual participant initiating this turn |

`kb_tenant` and `collections` are the resulting **read-only** knowledge scope. Model arguments cannot set this scope. Use only collections appropriate to the whole audience of a shared chat, including its history. Removing a grant cannot erase content already delivered to a conversation.

For a personal Agent, use a separate approved service origin and configuration. Omit `app_id` from the grant, use the personal tenant, and set `actor_type` to `HUMAN` and `actor_id` equal to `user_id`. Omit `allowed_app_ids` in Runtime, and install using the creator's personal management flow with `?agent_id=...`.

## 2. Start the bridge

1. Set `origin` to the public HTTPS origin of your OmniMind reverse proxy, without a trailing slash or path. HTTP is restricted to loopback development. Only expose POST `/integrations/lampos/search`, `/integrations/lampos/sequence` and `/integrations/lampos/evidence` to Runtime. Keep the dashboard, file routes, and administrative endpoints private. Set `OMNIMIND_ACCESS_FILE` for any remote deployment. A dedicated bridge worker can use a file containing `{"tokens":[]}` to deny ordinary API calls. Without this setting the service accepts only a loopback host and client.
2. Set `jwks_file` to a pinned **public** LampOS workload JWKS. Relative paths resolve from the config directory. Each runtime key must include `iss=spiffe://lamp/svc/runtime`, `kid`, `kty=OKP`, `crv=Ed25519` and the base64url public value `x`. Keep private signing material on LampOS.
3. Set `OMNIMIND_LAMP_CONFIG` to the path of the local JSON configuration. Supply the same random `OMNIMIND_LAMP_HMAC` value to OmniMind and LampOS Runtime via deployment secret management. Use at least 32 random bytes encoded as text. Keep this value separate from business app credentials.
4. Start [OmniMind](../../README.md) against the prepared knowledge store. Replace the local JSON file atomically to change `grants`. The next tool call rechecks the full grant, including in active conversations. An in-flight call keeps its snapshot. If the file is missing or invalid, the bridge returns 503 until the operator restores a valid policy. Restart workers after changing the origin, verification keys, or secret. For signing key rotation, deploy the old and new public keys together before switching the issuer.

The adapter verifies the raw HTTP body signature and the signed runtime passport for the exact endpoint, action, conversation, and Agent. Preserve signed body bytes and headers through your ingress. Keep clocks synchronized. A valid signature can only access data covered by a matching local grant.

## 3. Approve and install the tools

Copy [runtime.example.yaml](runtime.example.yaml) and [lamp-extension.yaml](lamp-extension.yaml) to the deployment directory. In both copies, replace the sample URLs with the configured origin plus the three paths. Update the approved app and Agent IDs. Merge the destinations into Runtime's `remote_tools.endpoints` and deploy that configuration. The extension alone cannot add a new trusted destination.

For the business app, use LampOS's authenticated management flow. From the trusted business backend, send the **unwrapped YAML file** to the following endpoint using the application's normal server-side identity headers.

```http
POST /v1/agent-api/plugins/install?app_id=support
Content-Type: application/yaml
```

Query `GET /v1/agent-api/plugins?app_id=support` for the installation inventory. Grant the Agent the required tool names in its effective policy. When upgrading from 1.1.0, add the sequence destination to the proxy and Runtime before deploying the updated manifest. Include `omnimind_sequence` in the Agent policy for ordered queries. The business client can continue posting to `/v1/agent-api/agents/manual-expert/messages`. To remove this binding, use `DELETE /v1/agent-api/plugins/omnimind?app_id=support`.

## 4. Verify each layer

Run the contract tests from the OmniMind checkout after installing the development extra.

```sh
python -m pytest -q tests/test_lampos.py
```

To validate the YAML with the target LampOS version, set `BRIDGE` to this directory's absolute path and run the following **from the LampOS checkout**. This only calls its Go manifest parser.

```sh
go run -mod=readonly "$BRIDGE/check_manifest.go" "$BRIDGE/lamp-extension.yaml"
```

### Cross-language smoke test

The optional [Go client](smoke/main.go) uses the checked-out LampOS identity and HTTP tool implementations to call the [Python fixture](smoke/serve.py). The fixture starts a loopback-only OmniMind server with a temporary SQLite catalog, two manuals, three generated images and a six-second clip indexed in two collections. The smoke command generates its own test keys. It does not need a running LampOS service, external model, or real credentials. Keep the checked-in examples unchanged and configure deployments with copies.

Install OmniMind's dependencies in your Python environment and prepare the target LampOS checkout with Go and its module dependencies. From that **LampOS checkout**, set `BRIDGE` to the absolute path of this directory and `PYTHON` to the absolute path to the OmniMind Python interpreter. On Windows, the equivalent environment binary is `.venv\Scripts\python.exe`.

```sh
go run -mod=readonly "$BRIDGE/smoke/main.go" "$PYTHON" "$BRIDGE"
```

Success produces four PASS lines covering collection filtering, evidence expansion, image-to-image similarity and both original time ranges for a red-to-blue video sequence. The test exits after closing the local service. It exercises the real extension parser, runtime delegation, HTTP transport and Python index. Agent management, model tool selection and external deployment still require acceptance testing.

### Business acceptance

Send a question about the test manual through the business Agent API. Verify a search call, a matching evidence ID, the cited version, and a page or timestamp when available. For the included field guide, ask “Where is the Tide sound exhibit?” and check for the North Hall on level two. Repeat with a separate, ungranted participant. A listing in the plugin inventory alone does not exercise remote delivery.

| Status | Check |
| --- | --- |
| 401 | Pinned runtime public keys, signed body, exact public URL, clock and tool name |
| 403 | App, Agent, account, participant and collection grant |
| 413 | Tool argument payload exceeds 16 KiB |
| 422 | Invalid arguments or evidence unavailable in this scope. LampOS can request corrected input. The ordinary REST API still uses 404 for unavailable evidence. |
| 503 | Check policy availability, startup trust settings and the configured inference service |
