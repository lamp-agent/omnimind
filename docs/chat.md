# Follow up on a cited source · 限定资料追问

[中文说明](#中文说明) · [Workspace](local.md) · [Answer verification](answers.md) · [Shared library](shared-library.md)

Open **Chat** from the desk, or visit [the local chat window](http://127.0.0.1:8765/?chat). Start with a question such as “Where is the Maple exhibit?” and inspect a citation. Choose the follow-up action under a cited answer to restrict the next questions to those sources. You can now ask “Opening hours?” and reach a different page of the same document. Release the selection before asking about another venue or a separate price list.

The transcript stays in memory in this tab, up to 20 turns. Reloading starts a fresh chat. Each request contains a question, optional collection and response limit, and an optional list of citation IDs. Earlier answers and messages are never submitted as evidence. Ordinary questions search the current collection, or all authorized collections when no collection is selected. Source selection is explicit. A pronoun such as “it” may still be ambiguous. Include the subject when needed.

## Python and CLI

Use one current evidence ID per selected source. A source can be a text document, a PDF or an indexed media file. For recordings, text answers require a transcript or other usable supporting text. Use the separate [media reviewer](perception.md) to inspect the underlying pixels and sound with an approved model.

~~~python
first = kb.answer(who, "Where is the Maple exhibit?", collection="guides")
if first["grounded"]:
    ids = [first["citations"][0]["id"]]
    matches = kb.search_sources(who, "Opening hours", collection="guides", context_ids=ids)
    reply = kb.answer(who, "Opening hours?", collection="guides", context_ids=ids)
~~~

~~~sh
omnimind ask "Where is the Maple exhibit?" -c guides
omnimind search-sources "Opening hours" -c guides --context FIRST_EVIDENCE_ID
omnimind ask "Opening hours?" -c guides --context FIRST_EVIDENCE_ID
~~~

## HTTP

Send this body to `POST /api/search/sources` for ordinary evidence hits or `POST /api/answer` for an answer with supporting quotes. Replace the example ID with a real citation ID.

~~~json
{"query":"Opening hours?","collection":"guides","context_ids":["FIRST_EVIDENCE_ID"],"limit":5}
~~~

- The list contains 1 to 6 unique evidence IDs from distinct current source revisions. The server resolves them and runs retrieval, reranking and any additional reading passes in a single read transaction. You can reach another page or window in the same revision. The originating page has no bonus.
- Missing, archived, deleted, out-of-collection or inaccessible IDs make the whole selection unavailable (HTTP 404). An explicitly unauthorized collection returns 403. Invalid, empty or duplicate selections return 422. There is no automatic retry over a wider collection. If an update commits during an in-flight read, that response can reflect the previous snapshot. The next call rechecks the citations.
- To ask without a restriction, omit `context_ids` on `/api/answer`. In Python, passing `None` to `kb.answer` also indicates an ordinary question. Never turn a failed lookup into an empty selection and then drop the restriction automatically.
- The [answer reader](answers.md), including any configured external model, receives only newly retrieved passages from the selected scope. Use hybrid or default sound settings for mixed documents. A service configured for CLAP alone searches audio only.
- A historical citation can still be followed with `GET /api/evidence/{id}` if access remains valid. The user can reread the old version and choose a current citation to resume. Revoking access prevents future reads. It cannot withdraw information already delivered.

## When the next question might need another source

The chat view and `/api/answer` honor the explicit selection. For an agent that is allowed to search outside a tentative source, `POST /api/search/sources` supports the following optional policy.

~~~json
{"query":"Is there a shuttle?","collection":"guides","context_ids":["FIRST_EVIDENCE_ID"],"include_other_sources":true,"limit":5}
~~~

The server verifies every ID before searching. It keeps the first result from the authorized collection, visits up to two hits from the selected sources, then fills from the two lists in that order. Duplicate evidence IDs are skipped. Preserve response order. The individual scores come from different searches. `scores.global_rank` and `scores.context_rank` use one-based positions within each candidate list. A missing position is `null`.

In Python use `kb.search_sources(..., include_other_sources=True)`. For the CLI, add `--include-other-sources` to `search-sources`. The MCP tool `kb_search` and LampOS tool `omnimind_search` accept the same JSON with a maximum of ten results and expose both ranks at the top level of each hit. Use this option only with permission to search other sources. See the [follow-up evaluation](dialogue-retrieval.md).

## 中文说明

![限定手册后从第一个片段追问到第三个片段](assets/chat-zh.png)

可以用项目中[茶艺馆](../examples/chat/tea-house.md)和[摄影展](../examples/chat/gallery.md)两份虚构的参观资料复现。将两个文件上传到同一测试集合。截图使用相同事实的长版资料，片段号会有差异。

打开工作台的“对话”，或直接访问[独立对话窗口](http://127.0.0.1:8765/?chat)。先问“茶艺馆在哪里？”，点引用核对原文。选择在这些资料中追问，再问“开放时间呢？”。系统可以在同一份资料的其他页寻找答案。要转到其他展馆或另一份票价表时，先解除限定。

此时问“摄影展入场费呢？”，限定的资料里没有答案。解除限制后重复问题，系统可以引用摄影展资料中的“30 元”。

每次可以限定 1 至 6 份资料，每份选一条当前版本的证据 ID。开启范围限制后，仅在这些原件内重新检索。来源不在授权范围、已删除或修订时，整组请求都会停止。已有历史引用在保留权限时仍可回看。需要继续时请重新选择当前版本。

本标签页只在内存中保留最近 20 轮，刷新后清空。对话历史和上轮答案不会自动传给模型。追问尽量包含具体属性或对象名称。音视频文字问答需要转写或描述。若使用只搜声音的 CLAP 模式，改回混合模式后再查纯文字。使用外部模型前，请核对该服务是否获准读取选中的内容。

业务 Agent 可用 `kb_search` 或 `omnimind_search`，传 `context_ids` 默认只查所选资料。如果上一轮命中只是线索，且用户允许在原有授权范围内检索其他资料，可另外传 `include_other_sources: true`。这个选项仅用于检索，不会改变聊天窗口主动限定的范围。缺失、过期或越权证据都会使整次请求失败。
