# LampOS × OmniMind

[简体中文](README.zh-CN.md) · [Two Agents sharing public records with separate private collections](agents/README.md#two-agents-in-one-application)

Give a business Agent access to selected knowledge collections through the existing LampOS Agent API. Extension 1.13.0 publishes nine read-only HTTP tools. The service checks every call against the verified participant and the knowledge grant. **Timed quotes, ticket checks and policy checks require explicit grants.** Existing configurations keep their original access.

Run the [five support cases](acceptance/README.md#five-support-cases) to verify the complete lookup and field review workflow, including conflicting sources and two actors on one account. Use [the local model acceptance test](acceptance/README.md) to check whether an Agent can find a manual, reopen the evidence and cite its ID through the Agent API. It runs with a temporary gateway and two synthetic manuals.

For one-question support workflows, [display the committed tool receipt](../../docs/lampos-tickets.md#read-a-ticket-in-your-backend). The [backend example](ticket_client.py) reads the Agent API history and uses the cited passage, version and evidence ID directly, even if the generated answer omitted the reference.

| Tool | Input | Response |
| --- | --- | --- |
| `omnimind_search` | `query`, `evidence_id` for similarity, or both, with optional `collection`, `modalities`, `group_by` and `limit` (normally 1–10, default 5). Use `prior_questions` or `context_ids` for follow-ups, or `attachment_limit` to find linked media | `hits` with evidence IDs, titles, versions, collections, modalities, page numbers or time spans and up to 450 characters of text. Optional `attachments` include the source quote |
| `omnimind_evidence` | `evidence_id` from an authorized hit, optional `offset` and `related_limit` (0–10, default 0) | `evidence` with up to 6,000 characters, a `truncated` flag and `next_offset` for continuation. Positive `related_limit` adds `related` |
| `omnimind_sequence` | Two distinct event descriptions `first` and `then`. Optional `collection`, `max_gap` in seconds (0–21,600, default 60), `limit` (1–5, default 3) | `pairs` with two evidence excerpts under `first` and `then`, the `gap` in seconds and a ranking `score` |
| `omnimind_moments` | A single `query` (1–2,048 characters). Optional `collection`, `max_gap` in seconds (0–21,600, default 3), `min_query_score` (0–1, omitted by default), `limit` (1–5, default 3) | `moments` with `document_id`, `start`, `end`, `score` and citable `segments` from the current revision |
| `omnimind_quotes` | `phrase` (2–160 characters). Optional `channel`, WebVTT `voice`, `match`, `collection`, `required_tags`, `evidence_ids` and `limit` (1–5, default 5) | `status`, `truncated` and timed `hits` with the original quote, evidence ID, revision and any explicit voice label |
| `omnimind_lookup` | A complete `code`, optional `collection`, `required_tags` and `limit` (1–10, default 5) | `hits` with current evidence IDs, quotes and character offsets, plus `truncated` |
| `omnimind_review` | `evidence_ids` and either `field` with optional `code` and `expected` or a media `question` with optional `require_channels`. Optional `collection` and `required_tags` | `status`, `citations`, `missing_ids` and an `answer` for supported media observations |
| `omnimind_ticket` | One support `question`, optionally with `code`, `field`, `expected`, `collection` and `required_tags` | The value for the specified product, firmware and fault code, with status, reason and citations |
| `omnimind_policy` | `code`, `department`, business date `on` and `field`, optionally with `collection` and `required_tags` | The value from one applicable rule, with status, reason, dates and citations |

Use `{"query":"warranty period","group_by":"document","limit":3}` to compare up to three documents. Each hit is the highest-ranked matching segment for one document. Omit `group_by` or set it to `"evidence"` to retrieve multiple matching pages or clips from the same document. You can combine either mode with an authorized reference ID and the usual collection or modality filters.

All nine tools include an opaque `document_id` with each evidence record. It identifies a specific revision, even when two documents share a title. A new revision gets a new ID. Use `evidence_id` for citations, evidence expansion and similarity search. The document ID cannot be used in its place.

### Check a ticket or policy in one call

Each tool works on current records in the caller's authorized collections. Grant it directly. It can complete a check without separate lookup or review permissions. Specify `collection` to narrow the search and `required_tags` for 1–8 exact tags. Omit unused filters. Never retry by dropping a requested filter.

For [a support ticket](../../docs/tickets.md), suppose the manual is tagged `model:Maple` and `v2` and contains a field named `Remedy`. Call `omnimind_ticket` once.

```json
{"question":"How do I resolve E17 on Maple v2?","field":"Remedy","collection":"published-manuals"}
```

To display the result in a [ticket card](../../docs/lampos-tickets.md#select-the-same-records), set `field="Remedy"` and `collection="published-manuals"` on `TicketTurn` and require those two arguments in the tool call. Only a field belonging to E17 can answer this question. A remedy listed under E18 cannot fill the gap. Add `expected` to check a proposed value. A `mismatch` returns the documented value. Cite the exact quote and `evidence_id`.

For [a policy](../../docs/policies.md), call `omnimind_policy` with the department and field labels used in the source. With [travel.txt](../../examples/policies/travel.txt) imported into `published-manuals`, the following check returns 320 元. Change the date to 2026-10-08 for 420 元. The [business backend example](../../docs/lampos-policies.md#show-a-policy-in-a-lampos-application) checks which rule the Agent used. For this call, set `collection="published-manuals"` on `PolicyTurn` as well.

```json
{"code":"TR-7","department":"研发部","on":"2026-10-07","field":"住宿上限","collection":"published-manuals"}
```

The check uses the business date in the question. The import timestamp has no bearing on which rule applies. It requires a complete, single-segment text file and one applicable entry. Read the dates in the citation's `scope`. Overlapping entries with different values produce `conflict`. Equal overlapping values remain ambiguous.

Both tools leave `answer` empty on `conflict` or `insufficient`. Show competing quotes or ask for clarification. More than six matching passages return `reason: truncated`. Narrow the selection before drawing a conclusion.

### Check a product code against a manual

Suppose the manual is tagged `model:Maple` and contains a line `SKU: SKU-209`. Call `omnimind_lookup` with the full code.

```json
{"code":"SKU-209","collection":"published-manuals","required_tags":["model:Maple"]}
```

Codes are 2–64 ASCII letters or digits with optional internal separators `-`, `_`, `.` and `/`. Case is ignored. A lookup for `SKU-209` excludes `SKU-209/2`. Each document must have **all** the supplied tags (1–8 distinct exact strings). If `truncated` is true, narrow the scope before making a claim about all matches.

Choose up to six distinct `evidence_id` values from the results. Send them to `omnimind_review`, repeating the same `code`, `collection` and `required_tags`.

```json
{"evidence_ids":["<evidence_id>"],"collection":"published-manuals","required_tags":["model:Maple"],"code":"SKU-209","field":"SKU","expected":"SKU-209"}
```

Use `code` to bind the field to the right entry. If E17 has no remedy in the source and E18 says “Reset”, a check for E17 must leave the remedy unresolved. If the code appears only in derived text or its association is unclear, open the original. Omit `code` for a field check that does not target a specific identifier.

A field check reads complete lines in text or PDF passages. A matching line yields a citation with the original `quote`, the extracted `value` and character offsets `[quote_start, quote_end)` within the passage. With `code`, the citation also locates the original spelling using `code`, `code_start` and `code_end`. Both ranges count Unicode code points and exclude the end position. Read `status` before using the value.

- `matched` or `mismatch` compares the shared value with `expected`. Omit `expected` for a consistency check (`consistent`).
- `conflict` means the cited values disagree. Show the differing values and their sources.
- `insufficient` means the selection cannot establish a value. Check `missing_ids` for gaps.

For media, use a separate call such as `{"evidence_ids":["<image_evidence_id>"],"question":"What color is the panel?"}`. Omit `code`, `field` and `expected`. For a media question, you can supply `require_channels` with one or more distinct values from `audio`, `frame`, `image` and `pdf`. For example, use `{"evidence_ids":["<video_evidence_id>"],"question":"Does the signal coincide with the flash?","require_channels":["frame","audio"]}` to require both a sampled frame and audio. Check for `insufficient` when the selected samples or citations cannot cover the requested channels.

This mode is disabled by default. To enable it, configure [the reviewer](../../docs/perception.md) and set `OMNIMIND_AGENT_MEDIA_REVIEW=1` for the OmniMind service. Allow media in the corresponding knowledge grant. The reviewer receives the question and selected image, PDF page, audio or video samples. An `observed` response includes the model's `answer` and `reviewed` samples in its citations. Treat these observations as untrusted. With `insufficient`, leave the question open. Check that media preparation and inference together fit the manifest’s 60-second review timeout before enabling this mode.

Both tools use current evidence only. If any selected ID is stale, unavailable or outside the filters, review returns 422 for the entire selection. Find current evidence under the original filters before retrying.

### Follow up using earlier questions

If the user asks where the entrance is without naming the gallery again, call `omnimind_search` with `{"query":"Where is the entrance?","prior_questions":["Which museums are nearby?","Where is the Maple gallery?"],"limit":5}`.

The business app selects 1–3 earlier user questions, oldest first. Use them only with permission to read and share them and with unchanged participants, grants and collection. Otherwise start a fresh search. Exclude assistant replies, system messages and tool output. The service checks current access on every call. It cannot establish authorship or consent from the text.

Each question must have nonblank text. Search trims the current question and joins it to the trimmed earlier questions, newest first, using `\n`. The combined text must fit in 2,048 characters including line breaks. The only other permitted fields are `collection` and `limit` (1–10, default 5). A null or empty list, `context_ids`, or other options including explicit defaults will fail validation.

The first two places go to current matches when available. Search then adds distinct evidence in order of rank for the combined text and fills any remaining places from the current question. Each hit retains its `evidence_id` and adds `question_rank` and `history_rank` respectively. Each rank starts at 1 or is `null` if absent. With `limit` 1 or 2, only the current search runs and `history_rank` is always `null`.

This option applies only to retrieval.

### Follow up within selected sources

Call `omnimind_search` with `{"query":"north entrance","context_ids":["<guide evidence_id>","<floor plan evidence_id>"],"limit":3}`. Supply one current `evidence_id` from each selected source. Use `document_id` to distinguish different revisions or sources with the same title. All passages in those revisions are eligible. A citation on page 1 can lead to a hit on page 2. The response keeps its ordinary `hits` format. Verify each new `evidence_id` and cite the returned passage.

Use a nonblank query and 1–6 distinct nonblank IDs, each at most 128 characters. The optional arguments are `collection`, `limit` (1–10, default 5) and `include_other_sources`. Omit `group_by` even when it would be set to `"evidence"`. The service rejects `null`, an empty list, multiple IDs for one source or any combination with other filters.

If a follow-up question might involve another source, use `{"query":"ticket prices","context_ids":["<guide evidence_id>"],"include_other_sources":true}`. This also searches the other authorized sources under the same collection filter. Only expanded hits add `context_rank` for the selected sources and `global_rank` for all authorized sources in that scope. Ranks start at 1. A `null` rank means that search did not return the passage. If both returned it, the passage appears once with both ranks.

Omit the option or set it to `false` to stay within the selected sources. It accepts JSON booleans only and requires valid `context_ids`, even when set to `false`. Never enable it to retry an unavailable source.

Every call rechecks all IDs. An unknown, inaccessible, retired or out-of-collection citation fails the entire request. Keep the scope restriction and request an updated citation. Never automatically retry without `context_ids`. To upgrade from 1.6.x, deploy the service and refresh the manifest. No new tool grants are needed.

### Search distinct PDF pages

Use `omnimind_search` with `{"query":"pavilion floor plan","group_by":"page","limit":3}` to return up to three PDF pages. Supply a nonblank text query, optionally with a `collection` and `limit` (1–10 pages, default 5). Omit `evidence_id`, `modalities`, `attachment_limit` and other filters. To upgrade from 1.5.x, deploy the service and refresh the manifest. Existing routes and permissions stay the same.

Each hit cites a real passage on a distinct page. Several pages can come from the same PDF. Use the passage's `evidence_id` with `omnimind_evidence` to verify the text and cite the title, version and `page`.

Read `page_ranks` as three one-based ranks in order of passage retrieval, whole-page word frequencies and the optional image and text index. A `null` entry means that ranking did not contribute. The third ranking is enabled when the indexed page count (`page_views_indexed`) covers all eligible pages (`page_count`) in the requested scope. These counts and ranks do not establish the factual accuracy of a passage.

### Find media cited anywhere in matching documents

Call `omnimind_search` with `{"query":"Quartz exhibition","limit":1,"attachment_limit":3}` to find a guide and up to three explicitly linked media documents. This mode accepts a nonblank text query, optional `collection`, `limit` (1–20 documents, default 5) and an optional `group_by` of `"document"`. Leave out `modalities`, `evidence_id` and other filters. Omit `attachment_limit` for the original `hits`-only behavior.

The usual `hits` contain one citation per matching document. The separate `attachments` list shares a budget of 1–10 items across all hits. It excludes documents already in `hits` and can be empty. A hit in the opening paragraph can lead to a picture cited several pages later in the same text or PDF revision. Each media citation has up to 256 characters of description. Match its `seed_id` to a hit's `evidence_id`, then verify the actual passage using `binding.text_id` and the media using `binding.media_id`. The passage has a zero-based `anchor_pos` and a page number in `anchor_page` if available. The selected quote in `anchor_text` is limited to 256 Unicode code points. If `anchor_truncated` is true, use the complete range in `binding` as described below.

### Follow a text-to-media binding

Call `omnimind_evidence` with `{"evidence_id":"<segment-id>","related_limit":3}` to request the original segment and up to three related references. With zero or no `related_limit`, the tool skips neighbor lookup and returns only `evidence`. A positive limit adds a top-level `related` list, possibly empty. Each reference includes the usual citation fields, a text excerpt of up to 256 characters and up to eight `links`. The request's `offset` applies only to the original segment.

**Only `binding` marks an explicit attachment recorded by a person.** Other neighbors may be inferred from shared terms or nearby positions in a document. Use them as leads and check the original evidence. Direct bindings rank first. Both directions carry the same `binding` object, for example `{"text_id":"abc","media_id":"def","start":3,"end":5}`. The range selects Unicode code points in the full stored text, starting at zero and excluding the end. For `A📷 北厅 blue`, it selects `北厅`. Media times stay in `start_seconds` and `end_seconds`.

Follow the neighbor's `evidence_id` with a new `omnimind_evidence` call. To read the selected text from the media side, use `binding.text_id` as `evidence_id` and `binding.start` as `offset`. Both lookups use the caller's current grant. Bindings only connect current revisions in one collection. A retired citation can still be read by an authorized caller but yields no related references. Operators can [create and remove bindings](../../docs/bindings.md) with a separate write grant. All nine Agent tools are read-only.

### Find a sequence of events

For a sequence query, the smoke fixture accepts `{"first":"red","then":"blue","max_gap":0.5}`. Both windows belong to the same current audio or video revision. The gap runs from the end of the first window to the start of the second. The service returns at most one pair per revision. Cite both `evidence_id` values and their `start_seconds` and `end_seconds`. Use `omnimind_evidence` to expand either excerpt beyond 450 characters. Empty results mean the retriever found no qualifying pair. Events within one window or overlapping windows cannot form a pair.

### Check a line from a meeting

Import [briefing.vtt](../../examples/meeting/briefing.vtt) into a collection the Agent can read. Give that Agent and participant explicit access to `omnimind_quotes`. To open the original line, also grant `omnimind_evidence`. Calls still go through the LampOS Agent API. The following JSON is the tool input.

~~~json
{"phrase":"send the draft","voice":"Lin Chen","channel":"subtitle"}
~~~

For a single named cue in an independent WebVTT file, a business backend can [verify the two tool results together](../../docs/lampos-quotes.md#show-a-verified-subtitle-in-a-lampos-app). This returns a source card with the complete line and timestamp, even when the Agent omits a detail from its final message.

The expected hit is at 5–8 seconds. A second speaker uses the same phrase at 9–12 seconds. Open the returned `evidence_id` to check the full sentence before attributing a promise. When the caller specifies a label, retain it even if the result is empty. A label indicates what the captions say about the speaker. It does not verify identity.

Omit unused fields. Use `"match":"han"` for Chinese script variants and cite the returned spelling. Explicit `evidence_ids` must all be current, authorized and timed. If `truncated` is true, narrow the search. An empty result cannot establish that nobody said the words. [Matching and timing details](../../docs/moment-quotes.md).

### Find audio and video segments

Use `omnimind_moments` when the caller provides one description, such as `{"query":"red then blue","max_gap":0.5}`. It can return one matching window or a sequence of windows from one audio or video revision. The outer `start` and `end` are seconds from the start of the recording. `max_gap` limits the time between successive windows. Each segment keeps its own `start_seconds`, `end_seconds`, `evidence_id` and up to 256 characters. Use `omnimind_evidence` and the segment's `next_offset` to continue.

Version 1.3.1 adds an optional `min_query_score` to `omnimind_moments`. Omit it to keep the original behavior. Supply a finite number from 0 to 1 only after checking examples from your own library with the same encoder. For illustration, `{"query":"red then blue","min_query_score":0.4}` returns `{"moments":[]}` if the best dense match for the **entire query** across the authorized audio and video segments in scope scores below 0.4. At or above 0.4, the tool returns the usual candidates, including those whose own scores are lower. The threshold applies once per request. This example value is specific to the illustration and should not be reused as a default for other libraries.

**A similar clip can be returned even when the requested event never occurred.** The score ranks candidates. It gives no probability that the event happened. Review the original segment or a reliable transcript before confirming an event. If verification is unavailable, identify the clip as a possible match and cite its time range.

Hits from `omnimind_search` and evidence expanded with `omnimind_evidence` include `version`, `is_current` and `retired_at`. For a saved ticket, policy or review citation, call `omnimind_evidence` with its `evidence_id` to check the revision. Search returns the current revision. A saved reference still resolves to the version that was cited. If `is_current` is false, identify it as historical and search again for current guidance.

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

Each grant can restrict the available tools. For example, add both keys below to the relevant grant for a support Agent that only checks fields after a lookup.

```json
{"tools":["omnimind_lookup","omnimind_review"],"media_review":false}
```

`tools` is the complete allowlist. Use distinct published names. An empty list blocks every route. Omitting it permits only the original six tools, subject to the other checks. `omnimind_quotes`, `omnimind_ticket` and `omnimind_policy` each require an explicit entry. Add any existing tools the Agent should keep. To allow only ticket and policy checks, add this to the matching grant.

```json
{"tools":["omnimind_ticket","omnimind_policy"]}
```

When you specify `tools`, media questions require `omnimind_review` in the list, `media_review: true`, the service switch and a configured reviewer. Existing grants with neither key inherit the service switch. Set `media_review: false` to deny media questions without disabling local field checks. Collection and identity restrictions always apply.

For a personal Agent, use a separate approved service origin and configuration. Omit `app_id` from the grant, use the personal tenant, and set `actor_type` to `HUMAN` and `actor_id` equal to `user_id`. Omit `allowed_app_ids` in Runtime, and install using the creator's personal management flow with `?agent_id=...`.

## 2. Start the bridge

1. Set `origin` to the public HTTPS origin of your OmniMind reverse proxy, without a trailing slash or path. HTTP is restricted to loopback development. Expose only the required POST destinations to Runtime. Under `/integrations/lampos/` the supported paths end in `search`, `evidence`, `sequence`, `moments`, `lookup`, `review`, `ticket` or `policy`. Keep the dashboard, file routes, and administrative endpoints private. Set `OMNIMIND_ACCESS_FILE` for any remote deployment. A dedicated bridge worker can use a file containing `{"tokens":[]}` to deny ordinary API calls. Without this setting the service accepts only a loopback host and client.
2. Set `jwks_file` to a pinned **public** LampOS workload JWKS. Relative paths resolve from the config directory. Each runtime key must include `iss=spiffe://lamp/svc/runtime`, `kid`, `kty=OKP`, `crv=Ed25519` and the base64url public value `x`. Keep private signing material on LampOS.
3. Set `OMNIMIND_LAMP_CONFIG` to the path of the local JSON configuration. Supply the same random `OMNIMIND_LAMP_HMAC` value to OmniMind and LampOS Runtime via deployment secret management. Use at least 32 random bytes encoded as text. Keep this value separate from business app credentials.
4. Start [OmniMind](../../README.md) against the prepared knowledge store. Replace the local JSON file atomically to change `grants`. The next tool call rechecks the full grant, including in active conversations. An in-flight call keeps its snapshot. If the file is missing or invalid, the bridge returns 503 until the operator restores a valid policy. Restart workers after changing the origin, verification keys, or secret. For signing key rotation, deploy the old and new public keys together before switching the issuer.

The adapter verifies the raw HTTP body signature and the signed runtime passport for the exact endpoint, action, conversation, and Agent. Preserve signed body bytes and headers through your ingress. Keep clocks synchronized. A valid signature can only access data covered by a matching local grant.

## 3. Approve and install the tools

### Create a manual assistant

This example uses the [LampOS Agent API at this revision](https://github.com/lamp-agent/lampos/tree/366ac20b255fabe5bb7c7596908f32ecfbc36987). First add `manual-expert` to the `support` application's `allowed_agent_ids`. For a static configuration, edit its entry in `tenant_apps`. The list with the same name on each Runtime endpoint governs tool calls. Configuring only those endpoints can still leave Agent creation blocked with HTTP 403.

If you already have an Agent, use its ID and instructions and proceed to installation. For a first run, create an assistant visible to users of a separate test application. From the trusted backend, send this JSON to `POST /v1/agent-api/agents` with `Content-Type: application/json`. Use the application's management credentials. Send `X-Lamp-App-Key` and identify the publisher in `X-Lamp-User-ID` and `X-Lamp-Actor-ID`. Keep the key on the backend.

```json
{
  "agent_id": "manual-expert",
  "visibility": "PUBLIC",
  "archetype": "TASK_SPECIALIST",
  "version": {
    "system_prompt": "Find the manual with omnimind_search. Open the matching evidence_id with omnimind_evidence. Quote the passage and give its version and complete evidence ID. If evidence is missing, say what is missing.",
    "harness_defaults": {"max_recent_turns": 1, "max_steps": 5, "max_run_tool_calls": 4}
  }
}
```

Expect HTTP 201. For code lookups across a shared manual and separate private notes, see the [two-Agent example](agents/README.md#two-agents-in-one-application) before choosing a manifest.

### Install the full extension

Copy [runtime.example.yaml](runtime.example.yaml) and [lamp-extension.yaml](lamp-extension.yaml) to the deployment directory. In both copies, replace the sample URLs with the configured origin plus their respective paths. Update the approved app and Agent IDs. Merge the destinations into Runtime's `remote_tools.endpoints` and deploy that configuration. The extension alone cannot add a new trusted destination.

For the business app, use LampOS's authenticated management flow. From the trusted business backend, send the **unwrapped YAML file** to the following endpoint using the application's normal server-side identity headers.

```http
POST /v1/agent-api/plugins/install?app_id=support
Content-Type: application/yaml
```

Query `GET /v1/agent-api/plugins?app_id=support` for the installation inventory. Grant the Agent the required tool names in its effective policy.

For 1.13.0, deploy OmniMind first. Register `/integrations/lampos/quotes` with the proxy and Runtime before installing the nine-tool manifest. Enable the tool in the Agent policy and in the exact participant’s `tools` list. Existing grants keep their current access. From versions before 1.12.0, also register the `/integrations/lampos/ticket` and `/integrations/lampos/policy` endpoints.

From 1.10.x, update the manifest to use `require_channels` and check each media grant. From 1.9.x, also repeat the exact code on field checks after lookup.

From 1.8.x, also register `/integrations/lampos/lookup` and `/integrations/lampos/review`. Earlier versions should check all destinations against the Runtime example, including `sequence` and `moments`.

### Ask a question and verify the response

From the backend, send this JSON to `POST /v1/agent-api/agents/manual-expert/messages`. Keep the application key and change the user and actor headers to the actual account and participant, both `customer-42` in this example. Use fresh IDs for each new test conversation and save the request before submitting it.

```json
{
  "external_session_key": "guide-demo-01",
  "external_message_id": "guide-question-01",
  "upsert_session": true,
  "topology": "GROUP",
  "text": "Where is the Tide sound exhibit? Check the manual, quote it and include its version and evidence ID."
}
```

1. **HTTP 202 confirms acceptance.** Save the receipt's `run_id` and `session_id`. When `duplicate` is true, check the original request. If submission times out, reconcile it before retrying.
2. As the same account and participant, poll `GET /v1/agent-api/runs/{run_id}` with a deadline. Handle failures, pending approvals or a timeout before proceeding. On `COMPLETED`, read `GET /v1/agent-api/sessions/{session_id}/events?limit=100`. Match tool calls to results and the final reply for this run. Page through longer histories.
3. The field guide places the exhibit in the North Hall on level two. Compare the search hit and reopened passage by `evidence_id`, version and quote. Leave the answer unverified if the corresponding tool records are missing. See the dedicated receipt readers for [tickets](../../docs/lampos-tickets.md) and [policies](../../docs/lampos-policies.md).

### Update a manual or withdraw access

Publish a revision with the same knowledge tenant, collection and source identifier. Ask the Agent to search again and open the saved ID with `omnimind_evidence`. New searches should find the new revision. The old citation should show `is_current=false` while retained and accessible. The tool returns a passage and its location. Use an authorized desk session to inspect the original PDF or play the media. See the [shared revision check](../../docs/shared-library.md#check-a-revision-and-revoke-access).

To withdraw access for one participant or Agent, remove its matching `grants` entries and replace the OmniMind configuration atomically. Recheck both search and saved references. Earlier replies remain in the conversation. To uninstall the full extension **for the whole app**, use its management identity to call `DELETE /v1/agent-api/plugins/omnimind?app_id=support` and check the inventory again. Uninstalling leaves the OmniMind library and grant file in place.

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

The optional [Go client](smoke/main.go) uses the checked-out LampOS identity and HTTP tool implementations to call the [Python fixture](smoke/serve.py). The fixture starts a loopback-only OmniMind server with a temporary SQLite catalog, synthetic manuals, policy records, a PDF, generated images and a short clip. The smoke command generates its own test keys. It does not need a running LampOS service, external model, or real credentials. Keep the checked-in examples unchanged and configure deployments with copies.

Install OmniMind's dependencies in your Python environment and prepare the target LampOS checkout with Go and its module dependencies. From that **LampOS checkout**, set `BRIDGE` to the absolute path of this directory and `PYTHON` to the absolute path to the OmniMind Python interpreter. On Windows, the equivalent environment binary is `.venv\Scripts\python.exe`.

```sh
go run -mod=readonly "$BRIDGE/smoke/main.go" "$PYTHON" "$BRIDGE"
```

Expect **23 PASS lines**. The first 15 cover search scope, citations, linked images, grouped results, follow-ups, PDF pages and video timing. The next five check grants, firmware-specific tickets, dated policies and cases where the Agent should withhold an answer. The last three check access to captions, separate the same phrase by WebVTT label and rule out invalid or retired matches. The temporary service shuts down after the run.

### Share one revision across three MCP sessions

Install the package from the matching checkout in the environment selected by `PYTHON`. Run this second command from the same LampOS directory.

~~~sh
go run -mod=readonly "$BRIDGE/smoke/main.go" "$PYTHON" "$BRIDGE" --shared
~~~

An editor uses the HTTP API to change the opening time for `ALD-77` from 10:00 to 11:00. Three installed MCP bridges read the same revisions under separate grants. None may open the internal copy. The check revokes one grant and confirms that the two remaining sessions can still open both revisions. The LampOS runtime then looks up the new revision and opens both original citations on that same service. Expect one PASS line. This checks the MCP protocol and LampOS tools. Use each host's own configuration to verify the final installation.

### Business acceptance

Run the [Agent API checks](agents/README.md#本机核验) to install each extension in a separate temporary app. The full extension opens two caption citations. The two-tool example tests shared and private manuals in six sessions. Both use scripted tool choices.

Send a question about the test manual through the business Agent API. Verify a search call, a matching evidence ID, the cited version, and a page or timestamp when available. For the included field guide, ask “Where is the Tide sound exhibit?” and check for the North Hall on level two. Repeat with a separate, ungranted participant. A listing in the plugin inventory alone does not exercise remote delivery.

These statuses travel from OmniMind to LampOS Runtime. The business client may already have received HTTP 202 when a tool failure appears in the run history.

| Tool request status | Check |
| --- | --- |
| 401 | Pinned runtime public keys, signed body, exact public URL, clock and tool name |
| 403 | App, Agent, account, participant, collection and explicit tool grant. For a media question, also check the operator opt-in. |
| 413 | Tool argument payload exceeds 16 KiB |
| 422 | Invalid arguments or evidence unavailable in this scope. LampOS can request corrected input. The ordinary REST API still uses 404 for unavailable evidence. |
| 429 | The [per-grant rate or concurrency limit](../../docs/usage.md) was reached. Follow `Retry-After`. |
| 503 | Check policy availability, startup trust settings and the configured inference service |
