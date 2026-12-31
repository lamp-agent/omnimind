# 用工具回执展示工单依据 · Ticket cards for LampOS

[English](#read-a-ticket-in-your-backend) · [制度回执](lampos-policies.md) · [接入与授权](../integrations/lampos/README.zh-CN.md) · [示例代码](../integrations/lampos/ticket_client.py) · [评测结果](../integrations/lampos/acceptance/README.zh-CN.md)

Agent 查到了正确的手册，最后一句却漏掉了证据编号。客服界面仍然可以从同一会话的工具回执显示处理办法、原文、资料版本和完整编号。以下示例适合一次查一张工单的业务后端，使用 LampOS 的 Agent API 和安装包里的 `TicketTurn`。

## 接入步骤

1. 在 LampOS 创建业务 Agent，按[接入说明](../integrations/lampos/README.zh-CN.md)绑定 OmniMind。将 `omnimind_ticket` 同时加入 Agent 和对应业务身份的工具授权。将手册限定在该身份应当查阅的集合。
2. 告诉 Agent，群聊消息的 `body` 是客户原话。每张工单调用一次 `omnimind_ticket`，只传 `question`，原样保留型号、版本、故障码和标点。不要传入预期答案。遇到冲突或信息不足时不要推荐某个处理办法。
3. 由业务后端确定应用、账号和参与者。每张工单使用新的会话键和消息编号。把 [ticket_client.py](../integrations/lampos/ticket_client.py) 放到业务程序中，安装 OmniMind。下方函数复用已配置服务地址和应用密钥的 `httpx.Client`。
4. 提交后保存原始请求和 LampOS 接收凭据。收到运行完成通知后再用同一身份读取，或者[限时等待原请求](#wait-for-one-run)。若提交时连接中断，先在业务系统核实这笔提交的状态，避免重复发起。

## Read a ticket in your backend

Use a fresh LampOS GROUP session for one human participant and one ticket. Configure [the extension](../integrations/lampos/README.md) and explicitly grant `omnimind_ticket` to the Agent and viewer. Tell the Agent to copy the user's `body` into the tool's sole argument `question` and call it once. Use the [HTTP example](../integrations/lampos/ticket_client.py) with an authenticated backend client. The base URL ends in `/v1/agent-api/`. Keep the application key and receipt on the server.

~~~python
from uuid import uuid4
from omnimind.lampos_receipts import TicketTurn
from ticket_client import read_ticket, submit_ticket

def open_ticket(client, user_id, actor_id, question, *, collection=None, field=None):
    turn = TicketTurn(
        app_id="support",
        agent_id="manual-expert",
        user_id=user_id,
        actor_id=actor_id,
        external_session_key=uuid4().hex,
        external_message_id=uuid4().hex,
        question=question,
        collection=collection,
        field=field,
    )
    receipt = submit_ticket(client, turn)
    return turn, receipt

def finished_ticket(client, turn, receipt):
    return read_ticket(client, turn, receipt)
~~~

Set the client's `X-Lamp-App-Key` and use your own app and Agent IDs. The example sets `X-Lamp-User-ID` and `X-Lamp-Actor-ID` from your authenticated user context. Persist the returned pair privately and wait for completion before calling `finished_ticket`. If you already fetch the responses, use `turn.card(receipt=receipt, session=session, run=run, events=events)` directly. Set `agent_version` to require a specific revision.

| 结果 · Result | 界面处理 · What to display |
| --- | --- |
| `consistent` | 显示 `answer`，同时列出所有 `citations` 中的标题、版本、原文和完整 `evidence_id`。Show the literal answer with every source. |
| `conflict` | 并列展示不同值及各自原文。同一个证据编号也可能出现两种值。Keep both entries, including two values in a single passage. |
| `insufficient / missing_field` | 查到了编号，资料中缺少相应字段。Ask for a complete manual. |
| `insufficient / no_match` | 当前授权和版本下没有匹配编号。Confirm the model, firmware and code. |
| 其他 `insufficient` | 请用户补充条件或转交人工，保留 `reason`。Clarify the scope or escalate. |
| `ValueError` 或 HTTP 错误 | 不展示自动处理建议。检查身份、调用记录和运行是否完整。Withhold the card and check the run before any retry. |

手册里另一个固件下出现同一故障码时，先判断该条目是否适用。没有适用条目会返回 `no_match`。条目适用但缺少所问字段时，返回 `missing_field`。工单引用若有 `scope`，可展示型号和版本各自的原文。若有 `table`，可用 `header.quad`、`code_quad` 和 `value_quad` 在[对应 PDF 页](pdf-tables.md)定位列名、编号和值。页码从 1 开始，坐标相对于整页宽高归一化。

A code printed only for a different firmware can yield `no_match`. Use `missing_field` to request missing or unclear information. When available, the card preserves the quoted product and firmware labels in `scope`. For a PDF table, use `table.header.quad`, `table.code_quad` and `table.value_quad` on the cited page. Each coordinate is a fraction of the page width or height.

## 适用边界 · Scope

只处理新会话里连续的四个事件，即用户问题、一次工具提议、对应回执和 Agent 最终消息。工具结果是展示依据。即使模型遗漏、改写或编造编号，后端也只使用回执里的引用。模型的回答可单独展示。授权变化时应重新检查当前权限。历史卡片记录当时的结果。

The helper checks the submitted question, account, participant, application, Agent, session, completed run, event order, exact tool arguments and the paired tool result. Business events may omit the run ID, so it also checks the initiating message and sequence. The default field is `处理办法`. You can also pin a different label before submitting the question. Expected-value comparisons, extra tool calls, reused sessions, branches, attachments and multi-turn flows need separate handling.

Read all four responses through the authenticated Agent API. The helper checks consistency and cannot authenticate a transcript supplied by a browser. Treat titles, quotes and answers as plain text. Opening a source requires a fresh authorization check. A historical card does not establish current applicability.

[完成情况与原始模型回答分开计分](../integrations/lampos/acceptance/README.md).

## Select the same records

If an Agent can read both published and private manuals, choose the scope before asking it to look up a ticket. The optional `collection`, `code`, `required_tags` and `field` on `TicketTurn` describe the exact tool arguments your application expects alongside `question`. They are checked against the tool call and receipt. They do not edit the Agent prompt or change its permissions.

For the [English example](../integrations/lampos/README.md), supply the two filters below when calling `open_ticket`. In the Agent instructions specify “Call `omnimind_ticket` once. Copy `body` unchanged into `question`. Set `collection` to `published-manuals` and `field` to `Remedy`. Pass only those three arguments.”

~~~python
turn, receipt = open_ticket(
    client, user_id, actor_id, "How do I resolve E17 on Maple v2?",
    collection="published-manuals", field="Remedy",
)
~~~

If the backend also chooses an explicit code or tag list, include exactly those arguments in both places, preserving the tag order. Persist `dataclasses.asdict(turn)` with the receipt in a private backend record. Use `TicketTurn(**saved)` to load a JSON round trip. Omit `expected` for this workflow.

中文手册沿用“处理办法”时，调用 `open_ticket` 时只需额外指定 `collection="published-manuals"`。对应的 Agent 指令为“只调用一次 `omnimind_ticket`。`question` 原样使用群聊消息的 `body`，`collection` 固定为 `published-manuals`，只传这两个参数”。如果手册另用 `Remedy` 字段，构造函数和工具参数都要加上 `field="Remedy"`。后端指定的条件用于检查本次调用，实际授权仍由服务端决定。

## Wait for one run

If there is no completion notification, call `wait_turn` using the saved request, receipt and authenticated client. The helper sends only GET requests. It works for tickets and policies.

~~~python
from ticket_client import TurnStopped, wait_turn

def check_saved_request(client, turn, receipt):
    try:
        card = wait_turn(client, turn, receipt, timeout=30, interval=1)
    except TimeoutError:
        return {"state": "pending"}
    except TurnStopped as stop:
        return {"state": "review", "run_status": stop.status}
    return {"state": "complete", "card": card}
~~~

An approval wait or terminal state without a normal completion raises `TurnStopped`. A network timeout or elapsed deadline raises `TimeoutError`. A slow in-flight response can return late. The helper discards it. Resume using the same receipt. A timeout does not cancel a run or authorize a new submission. For an unexpected response or other HTTP error, hold the request for investigation before showing a result.

没有完成通知时，用原账号、原请求和后端保存的回执调用 `wait_turn`。默认每秒查询一次，等待预算为 30 秒。需要审批、运行失败或取消时用 `TurnStopped.status` 区分。超时后仍按原 `run_id` 查询，不要重新发送消息。已经发出的请求可能晚于时限返回，迟到的结果不会显示。回执不匹配或出现其他 HTTP 错误时，暂停展示，交由业务后端处理。
