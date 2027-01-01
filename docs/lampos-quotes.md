# 在 LampOS 业务应用中展示字幕原话

[English](#show-a-verified-subtitle-in-a-lampos-app) · [接入 LampOS](../integrations/lampos/README.zh-CN.md) · [按字幕署名查找](moment-quotes.md#按字幕署名查原话) · [业务端示例](../integrations/lampos/ticket_client.py)

[会议字幕](../examples/meeting/briefing.vtt)第 1 到 4 秒里，林岚和顾言都提到了“周四能交海报”。顾言说的是“周四能交海报初稿，终稿要等到周五。”客服要确认交付范围，需要看完整的发言。

`QuoteTurn` 从同一轮的两份工具回执生成卡片。第一份给出字幕署名、命中原文、时间和证据编号，第二份按编号打开原文。即使 Agent 最后漏写编号或改写了交付时间，卡片仍显示回执里的原句。

## 接入步骤

1. 将 [briefing.vtt](../examples/meeting/briefing.vtt) 导入 `published-manuals` 集合。使用带有 WebVTT 署名的独立字幕文件。
2. 按[完整扩展安装说明](../integrations/lampos/README.zh-CN.md#安装完整扩展)配置服务。给 Agent 和当前参与者的知识库授权同时开放 `omnimind_quotes` 和 `omnimind_evidence`。在已有 `tools` 名单中保留仍需使用的其他工具。
3. 让 Agent 每次在新会话里处理一条字幕请求。可使用下面的指令。

> 读取用户消息正文中的 JSON，按原样将各字段传给 omnimind_quotes。只有 status 为 located、truncated 为 false 且恰好一条命中时，再调用一次 omnimind_evidence，只传这条命中的 evidence_id。引用回查得到的完整文字、标题、版本、署名和时间。找不到或有多条结果时请用户补充条件，保留原有筛选范围。

4. 将 [ticket_client.py](../integrations/lampos/ticket_client.py) 放进业务后端。使用以 `/v1/agent-api/` 结尾的 `httpx.Client`，设置应用的 `X-Lamp-App-Key`。账号和实际参与者来自后端已确认的身份。应用密钥仅保存在后端。

## 后端代码 · Backend example

~~~python
import json
from dataclasses import asdict
from uuid import uuid4

from omnimind.lampos_receipts import QuoteTurn
from ticket_client import read_turn, submit_turn, wait_turn


def prepare_quote(app_id, agent_id, user_id, actor_id):
    args = dict(phrase="周四能交海报", voice="顾言", collection="published-manuals")
    turn = QuoteTurn(
        app_id=app_id,
        agent_id=agent_id,
        user_id=user_id,
        actor_id=actor_id,
        external_session_key=uuid4().hex,
        external_message_id=uuid4().hex,
        question="请核对这条字幕并给出完整原话。\n" + json.dumps(args, ensure_ascii=False),
        **args,
    )
    return asdict(turn)


def submit(client, saved):
    return submit_turn(client, QuoteTurn(**saved))


def citation(client, saved, receipt, *, completed=False):
    turn = QuoteTurn(**saved)
    if completed:
        card = read_turn(client, turn, receipt)
    else:
        card = wait_turn(client, turn, receipt, timeout=60)
    [source] = card["citations"]
    return source
~~~

先保存 `prepare_quote` 的返回值，再调用一次 `submit`。将返回的受理回执和原请求一起保存。HTTP 202 只表示已受理。收到完成通知后调用 `citation(client, saved, receipt, completed=True)`，没有通知时省略最后一个参数，按原 `run_id` 限时轮询。等待超时后可继续查原运行，避免重复发消息。[等待和停止条件](lampos-tickets.md#wait-for-one-run)

首次导入示例时，卡片应显示以下内容。向用户展示时请将标题、署名和字幕作为纯文本处理。

| 字段 · Field | 示例 · Example |
| --- | --- |
| `voice` | 顾言 |
| `quote` | 周四能交海报 |
| `text` | 周四能交海报初稿，终稿要等到周五。 |
| `start`, `end` | 1–4 秒 · seconds |
| `title`, `version` | briefing.vtt · 1 |
| `evidence_id` | 本次回查的完整证据编号 · full ID of the reopened passage |

## 什么时候不显示卡片

- 每次只核对一个新建的 GROUP 会话，依次为用户问题、查原话请求与回执、打开证据请求与回执、Agent 结束消息，共六个事件。多轮、重试、额外工具调用、身份或请求对不上时，暂停展示。
- 必填 `phrase` 和完整的 `voice`。姓名区分大小写。可同时指定 `collection`、`required_tags` 和 `channel="subtitle"`。首个工具必须原样传入后端选定的字段，省略其他参数。使用默认原文匹配。空结果、多条命中、截断结果和缺少第二步回查时，都无法生成卡片。
- 证据必须在回查时仍是现行版本。文件、版本、标题、集合、起止时间或原文不一致时，`QuoteTurn.card` 会抛出 `ValueError`。业务端应提示人工核对。音频转写没有字幕署名，内嵌字幕的回查时间对应视频片段，这两类资料请通过[工作台](workspace.md#在原件上找位置)直接核对。
- `text` 是打开的证据片段。超长字幕可能分为多段。署名来自字幕作者的标注，无法证明真人身份。卡片记录当时查到的版本，日后打开原件时请按当前查看者的权限重新读取。

## Show a verified subtitle in a LampOS app

In [briefing.vtt](../examples/meeting/briefing.vtt), two people use the same phrase at 1–4 seconds. Only the full line credited to 顾言 distinguishes the draft due Thursday from the final poster due Friday. The card gets the credit and matched words from the quote tool, then checks the citation against the reopened passage. The final assistant reply supplies no card fields.

1. Import the standalone WebVTT file into `published-manuals`. [Install the full extension](../integrations/lampos/README.md). Grant both `omnimind_quotes` and `omnimind_evidence` to the Agent and to the participating viewer in the knowledge grant.
2. Instruct the Agent to forward the JSON fields from the user message unchanged to `omnimind_quotes`. For exactly one hit with `status=located` and `truncated=false`, call `omnimind_evidence` once with just the returned `evidence_id`. Otherwise ask for clarification and keep the original filters.
3. Copy [ticket_client.py](../integrations/lampos/ticket_client.py) to the backend. Use the Python example above with a trusted `httpx.Client` whose base URL ends in `/v1/agent-api/` and whose headers include `X-Lamp-App-Key`. Keep credentials on the server. Use the authenticated account and participant for every request.
4. Store the result of `prepare_quote` privately before calling `submit` once. Save the HTTP 202 receipt alongside the request. Call `citation` to poll for up to 60 seconds, or pass `completed=True` after a completion notification. After a timeout, check the saved run again. If the backend already fetched all responses, use `QuoteTurn(**saved).card(receipt=receipt, session=session, run=run, events=events)` directly.

Use only responses fetched from LampOS by the backend. Each fresh GROUP session must contain exactly six events in order, from the user request through two tool calls and their responses to the final Agent message. The first call must supply the saved `phrase` and full case-sensitive `voice`, plus any explicitly selected `collection`, `required_tags` or `channel="subtitle"`. Omit other options to use literal matching.

Withhold the card on a `ValueError`, including missing, multiple, clipped or truncated matches, a changed revision, inconsistent source details, a different viewer or an extra tool call. Transcripts and embedded video windows need separate checks against the original. Render the returned fields as plain text. The `quote` preserves the matched wording and `text` contains the reopened segment, which can be part of a long cue. The voice label records a caption credit. Verify identity separately and recheck access before opening a saved source again.
