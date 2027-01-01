# Follow up on a cited source · 限定资料追问

[中文说明](#中文说明) · [Workspace](local.md) · [Answer verification](answers.md) · [Shared library](shared-library.md)

Open **Chat** from the desk, or visit [the local chat window](http://127.0.0.1:8765/?chat). Start with a question such as “Where is the Maple exhibit?” and inspect a citation. Choose the follow-up action under a cited answer to restrict the next questions to those sources. You can now ask “Opening hours?” and reach a different page of the same document. Release the selection before asking about another venue or a separate price list.

The transcript stays in memory in this tab, up to 20 turns. Reloading starts a fresh chat. When you have messages or a draft, uploading files keeps your current chat scope. Switching collections asks for confirmation before clearing the conversation and draft. Each answer request contains a question, optional collection and response limit, and an optional list of citation IDs. Earlier answers and messages are never submitted as evidence. Ordinary questions search the current collection, or all authorized collections when no collection is selected. Source selection is explicit. A pronoun such as “it” may still be ambiguous. Include the subject when needed.

For a [manual with fault codes](tickets.md), try “How do I fix E17 on Perch v2?” Include the model, firmware and code in the same turn, even when following up. A verified answer quotes the remedy and highlights the matching code and field. Open the citation to see the surrounding entries. A proposed action such as resetting a device does not count as evidence. If two manuals disagree, open the ticket check to compare them.

For a [dated policy field](policies.md), include the policy ID, department, business date and exact field name. Try `Policy TR-7, Engineering, 2026-10-31, Lodging limit` on the English example. The date is the one you supply, and the citation identifies the applicable entry.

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

## Search with earlier questions

Use this when a follow-up omits the subject. From an unrestricted chat, select up to three earlier user questions, review the selection and start a search. Results are candidate evidence. Open a source before choosing it for a follow-up. No earlier answer is sent as evidence. For a change of topic, use the current question alone. See the [full comparison](dialogue-history.md).

The HTTP endpoint is `POST /api/search/history`. Python uses `kb.search_history(who, query, prior_questions=[...], collection="guides")`. MCP `kb_search` and LampOS `omnimind_search` accept the same fields. In the CLI, repeat `--prior` once per earlier question. Supply one to three questions, **oldest first**.

~~~json
{"query":"And the price?","prior_questions":["Where is the Maple exhibit?","Does it offer a guided tour?"],"collection":"guides","limit":5}
~~~

~~~sh
omnimind search-history "And the price?" --prior "Where is the Maple exhibit?" --prior "Does it offer a guided tour?" -c guides
~~~

Use only questions the current participant permits the service and configured search models to receive. Keep the account, participants and collection the same. The service receives the text you send and cannot identify its origin. The server keeps no conversation for this operation. Do not supply answers, evidence IDs, filters or other search options with `prior_questions`. Never use it to bypass an explicit source limit.

Each question must be nonblank. The current question and previous questions together must fit in 2,048 Unicode characters after trimming, including a newline between each pair. The server searches the current question first. For a limit above two it runs another search in the same snapshot, appending the selected questions in reverse chronological order. It keeps up to two direct leaders, then the expanded hits, then the remaining direct hits. Each evidence ID appears once. The limit ranges from 1 to 10 and defaults to 5. `scores.question_rank` and `scores.history_rank` are one-based positions within the respective candidate lists or `null` when absent. At a limit of one or two the second search is skipped. A top position is no guarantee that the text answers the question.

## When the next question might need another source

The chat view and `/api/answer` honor the explicit selection. For an agent that is allowed to search outside a tentative source, `POST /api/search/sources` supports the following optional policy.

~~~json
{"query":"Is there a shuttle?","collection":"guides","context_ids":["FIRST_EVIDENCE_ID"],"include_other_sources":true,"limit":5}
~~~

The server verifies every ID before searching. It keeps the first result from the authorized collection, visits up to two hits from the selected sources, then fills from the two lists in that order. Duplicate evidence IDs are skipped. Preserve response order. The individual scores come from different searches. `scores.global_rank` and `scores.context_rank` use one-based positions within each candidate list. A missing position is `null`.

In Python use `kb.search_sources(..., include_other_sources=True)`. For the CLI, add `--include-other-sources` to `search-sources`. The MCP tool `kb_search` and LampOS tool `omnimind_search` accept the same JSON with a maximum of ten results and expose both ranks at the top level of each hit. Use this option only with permission to search other sources. See the [follow-up evaluation](dialogue-retrieval.md).

## 中文说明

[设备手册](tickets.md)可以直接问“Perch v2 报 E17，怎么处理？”。追问时也请在同一句中写清型号、固件和故障码。回答引用核实过的处理办法，点开编号可以在原文中看到故障码和对应字段。相邻条目只在详情里显示。两份手册说法不同时，可到「工单核对」逐条比较。

查[制度记录](policies.md)时可以输入“TR-7 研发部 2026-10-08 住宿上限是多少？”。当次输入需要写全编号、部门、业务日期和字段名。打开引用能看到对应的有效期。

![限定手册后从第一个片段追问到第三个片段](assets/chat-zh.png)

可以用项目中[茶艺馆](../examples/chat/tea-house.md)和[摄影展](../examples/chat/gallery.md)两份虚构的参观资料复现。将两个文件上传到同一测试集合。截图使用相同事实的长版资料，片段号会有差异。

打开工作台的“对话”，或直接访问[独立对话窗口](http://127.0.0.1:8765/?chat)。先问“茶艺馆在哪里？”，点引用核对原文。选择在这些资料中追问，再问“开放时间呢？”。系统可以在同一份资料的其他页寻找答案。要转到其他展馆或另一份票价表时，先解除限定。

此时问“摄影展入场费呢？”，限定的资料里没有答案。解除限制后重复问题，系统可以引用摄影展资料中的“30 元”。

每次可以限定 1 至 6 份资料，每份选一条当前版本的证据 ID。开启范围限制后，仅在这些原件内重新检索。来源不在授权范围、已删除或修订时，整组请求都会停止。已有历史引用在保留权限时仍可回看。需要继续时请重新选择当前版本。

本标签页只在内存中保留最近 20 轮，刷新后清空。有聊天记录或草稿时，上传资料会保留当前的对话范围。主动切换知识库时，工作台会先询问是否清空记录和草稿。对话历史和上轮答案不会自动传给模型。追问尽量包含具体属性或对象名称。音视频文字问答需要转写或描述。若使用只搜声音的 CLAP 模式，改回混合模式后再查纯文字。使用外部模型前，请核对该服务是否获准读取选中的内容。

### 结合最近的问题查资料

未限定来源时，可以选中本标签页中最近一到三个用户问题，检查内容后再发起检索。返回的是可打开核对的候选原件。用户换了话题时，优先单独检索本轮问题。若已限定资料，请保留原限制。详见[追问效果和代价](dialogue-history.md#中文摘要)。

通过 `POST /api/search/history`、`kb_search` 或 `omnimind_search` 调用时，按从早到晚的顺序给出 `prior_questions`。命令行用 `omnimind search-history "票价呢？" --prior "松涛茶艺馆在哪里？" --prior "有茶艺表演吗？"`。每轮去除首尾空白后，所有问题连同间隔换行符总计最多 2,048 个字符。服务只处理显式提供的问题。请确保当前身份、参与者和授权范围保持一致，并且所选问题允许发给已配置的检索模型。

~~~json
{"query":"票价呢？","prior_questions":["松涛茶艺馆在哪里？","有茶艺表演吗？"],"limit":5}
~~~

前两条优先保留当前问题的结果。余下位置参考所选历史问题，去重后仍有空位再用本轮单查结果补足。只允许额外指定集合和条数，不能与限定资料的参数一起发送。选择历史问题只影响这一次检索。

业务 Agent 可用 `kb_search` 或 `omnimind_search`，传 `context_ids` 默认只查所选资料。如果上一轮命中只是线索，且用户允许在原有授权范围内检索其他资料，可另外传 `include_other_sources: true`。这个选项仅用于检索，不会改变聊天窗口主动限定的范围。缺失、过期或越权证据都会使整次请求失败。
