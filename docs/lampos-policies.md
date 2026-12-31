# 在 LampOS 业务端显示制度原文

[English](#show-a-policy-in-a-lampos-application) · [工具授权](../integrations/lampos/README.zh-CN.md) · [制度格式](policies.md) · [工单回执](lampos-tickets.md)

同一个研发部员工，10 月 7 日入住和 10 月 8 日入住，适用的住宿上限可能不同。这里用[示例制度](../examples/policies/travel.txt)演示。规则以入住日期为准，金额为虚构数据。

1. 将样例导入专门的集合。为 LampOS 的业务 Agent 和当前使用者授权 `omnimind_policy`，并把知识库授权限制在该集合。
2. 从业务表单取得制度编号、部门、业务日期和字段名。把这四个值写进问题，同时保留在后端。告知 Agent 从群聊消息的 `body` 读取请求，只调用一次 `omnimind_policy`，只传 `code`、`department`、`on`、`field`。
3. 使用已登录的账号和参与者身份，每次查询新建一个会话。应用后端提交一次，保存请求和 LampOS 接收凭据。收到运行完成通知后，以同一身份读取结果。也可以使用[限时等待示例](lampos-tickets.md#wait-for-one-run)。提交中断时先核实原消息的状态，避免重复提交。
4. 根据工具回执显示金额、原文、证据编号和适用范围。若实际工具、参数、会话或引文不符合预期，`read_turn` 会抛出 `ValueError`。此时请人工核对，避免直接采用模型给出的金额。

## Show a policy in a LampOS application

Import the [example policy](../examples/policies/travel.txt) into a dedicated collection. [Enable the extension](../integrations/lampos/README.md) and grant `omnimind_policy` to the Agent and viewer for this collection. The example uses the check-in date. Keep the four requested fields in the backend. Tell the Agent to read `body` and call the policy tool once with exactly those fields.

Copy [ticket_client.py](../integrations/lampos/ticket_client.py) into the application. Use a backend `httpx.Client` with its base URL ending in `/v1/agent-api/` and the configured `X-Lamp-App-Key`. Supply your own application, Agent, user and participant IDs. Create a fresh GROUP session for each check.

~~~python
from uuid import uuid4

from omnimind.lampos_receipts import PolicyTurn
from ticket_client import read_turn, submit_turn


def check_stay(client, app_id, agent_id, user_id, actor_id, day):
    turn = PolicyTurn(
        app_id=app_id,
        agent_id=agent_id,
        user_id=user_id,
        actor_id=actor_id,
        external_session_key=uuid4().hex,
        external_message_id=uuid4().hex,
        question=f"请按制度 TR-7 核对研发部在 {day} 的住宿上限。",
        code="TR-7",
        department="研发部",
        on=day,
        field="住宿上限",
    )
    return turn, submit_turn(client, turn)


def completed_stay(client, turn, receipt):
    return read_turn(client, turn, receipt)
~~~

For a restricted collection, add `collection="published-manuals"` to the constructor and instruct the Agent to pass exactly the four fields above plus `collection` set to `published-manuals`. This matches the [extension example](../integrations/lampos/README.md). The backend can use [bounded polling](lampos-tickets.md#wait-for-one-run) with this same `PolicyTurn`.

Store the returned pair privately. To persist the request as JSON, serialize `dataclasses.asdict(turn)` and reconstruct it with `PolicyTurn(**saved)` from your backend's own record. After LampOS signals completion, use the same viewer to call `completed_stay`. A receipt that cannot be checked raises `ValueError`. Hold the decision for review in that case. If your backend already retrieves the individual responses, call `turn.card(receipt=receipt, session=session, run=run, events=events)` directly.

| 入住日 · Check-in | 结果 · Result | 原文依据 · Source |
| --- | --- | --- |
| 2026-10-07 | `consistent` · 320 元 | `失效日期：2026-10-08` · First excluded day |
| 2026-10-08 | `consistent` · 420 元 | `生效日期：2026-10-08` · First included day |
| 2027-01-31 | `consistent` · 420 元 | `有效期至：2027-01-31` · Last included day |
| 2027-02-01 | `insufficient` | 没有适用条目 · No applicable rule |

Only display `answer` for `consistent`. For a conflict, display the competing quotes without selecting an amount. For insufficient evidence, ask for clarification or escalate. Each citation includes a `scope` with the exact lines for the code, department and dates. Two rules in this example share one evidence ID. Keep the quote offsets to distinguish them.

仅在 `consistent` 时展示 `answer`。冲突时并列展示引文，证据不足时补充条件或转人工。`scope` 保留制度编号、部门和日期的原文位置。示例里的两条制度共用一个证据编号，区分它们要保留各自的引文起止位置。

Use only trusted events retrieved from LampOS. The card checks the quoted lines in the receipt. To check their absolute offsets against the source, open the referenced evidence. The card describes the evidence available for this turn. Before reusing an old card, run a new check for the same business date with the current viewer's permissions. A later amendment may change which rule applies.

若按[扩展示例](../integrations/lampos/README.zh-CN.md)限定集合，在 `PolicyTurn` 里加上 `collection="published-manuals"`，并告诉 Agent 在原有四个参数之外只多传 `collection`，取值为 `published-manuals`。两端必须一致。

后端可以把 `dataclasses.asdict(turn)` 保存为 JSON，读取后用 `PolicyTurn(**saved)` 恢复。只使用后端留存的请求和直接从 LampOS 取回的事件。卡片核对回执中的引文，保留查询当时的依据。核验原文中的绝对位置时，请按证据编号打开原件。再次办理同一笔业务时，请以当前查看者的权限、原业务日期重新核对。之后发布的修订可能改变适用条款。
