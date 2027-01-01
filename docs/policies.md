# 按业务日期核对制度 · Policy checks

[English](#check-a-policy-by-date) · [工作台](workspace.md) · [HTTP](server.md) · [MCP](mcp.md) · [LampOS 制度回执](lampos-policies.md) · [工单](tickets.md)

员工 10 月 7 日住店，月底才报销。资料里有两版住宿标准，应当看哪一版？先确定制度用哪一天算，再按这一天核对。下面的[示例](../examples/policies/travel.txt)假设制度以入住日期为准，金额为虚构数据。

~~~text
制度编号：TR-7
适用部门：研发部
生效日期：2025-02-01
失效日期：2026-10-08
住宿上限：320 元

制度编号：TR-7
适用部门：研发部
生效日期：2026-10-08
有效期至：2027-01-31
住宿上限：420 元
~~~

将示例保存为 UTF-8 文本，上传到单独的「出差制度」集合。在[工作台](workspace.md)选择「制度核对」，输入 `TR-7`、`研发部`、`2026-10-07` 和 `住宿上限`。当天是 320 元，10 月 8 日起是 420 元。点击出处可以核对编号、部门、起止日期和金额。用命令行也可以复现。

~~~sh
omnimind ingest examples/policies/travel.txt -c travel
omnimind policy TR-7 --department 研发部 --on 2026-10-07 --field 住宿上限 -c travel
omnimind policy TR-7 --department 研发部 --on 2026-10-08 --field 住宿上限 -c travel
~~~

**日期范围**。`生效日期` 包含当天。结束条件二选一。`失效日期` 从当天起不再适用，`有效期至` 包含当天，也可明确写成 `有效期至：长期有效`。省略结束条件时无法核对。调用方必须提供具体日历日期。时区和业务事件的选择由调用方确定。

**资料范围**。[LampOS](../integrations/lampos/README.zh-CN.md) 业务 Agent 需在授权名单中明确加入 `omnimind_policy`，传入与下方 HTTP 示例相同的字段。只检查当前授权可见、符合集合和所有指定标签的现行原文。每份 `.txt` 需完整放进一个片段，建议不超过 1,000 个字符。每条记录从制度编号开始，每行一个键值对，记录之间空一行。部门名称和业务字段按原文逐字匹配，编号忽略英文大小写。每个部门单独写一条。如果一条记录的适用部门写成“财务部及运营部”“运营部｜财务部”或“运营部＋财务部”，核对运营部时会返回 `invalid_record`，请先拆成两条再查。部门继承、同义词、例外条款和任意自然语言需要人工核对。需要查过去有效的标准时，保留带日期的旧条款，例如上面的第一条。覆盖同名文件后，旧修订可以在版本历史中查看，但不再参与制度核对。

**多字段与附加条件**。一个条目只查一个业务值时，按示例直接写字段名即可。如果同一条目还有其他输出值，每个业务字段都要加 `字段.` 前缀，例如分别写两行 `字段.住宿上限：420 元` 和 `字段.提交时间：09:30`，查询时仍输入 `住宿上限`。请勿将适用地区或例外条款标成输出值。含额外条件的制度应由人工核对。值内不接受等号或额外冒号，24 小时制的 `HH:MM` 除外。

**如何区分时间**。`on` 是业务发生的日期。`created_at` 是入库时间。历史检索的 `as_of` 用于还原某个时间点的资料库。比如 12 月导入的文件可以说明 10 月的标准，但它不会出现在 10 月的资料库快照里。

## 在聊天里核对

导入上面的示例文件后，选择它所在的集合。打开[聊天](chat.md)或问答，输入“TR-7 研发部 2026-10-07 住宿上限是多少？”，再问“请按制度 TR-7 核对研发部在 2026-10-08 的住宿上限”。前一天的上限是 320 元，换版当天是 420 元。点开来源可以核对制度编号、适用部门、生效日期、结束条件和金额五处原文。

每次请明确写出一个编号、一个部门、一个业务日期和一个字段。日期采用 `YYYY-MM-DD`，字段名、部门名沿用原文。即使限定文件追问，也要在当次输入中给出这四项。问题中猜测的金额不会替代原文。缺少业务日期时不会默认使用今天。有效期缺失、两条记录同时适用或查询范围过大时，聊天会暂停给出数值。可以在「制度核对」中查看候选来源和原因。

普通说明题可以在没有制度编号的情况下查找一般资料。如果命中的原文是按部门和日期编排的制度记录，涉及金额或标准时仍需补齐核对条件。

这里只核对原文字段。报销资格、例外条件和应当使用哪个业务日期需要另行确认。业务系统请直接传入下方制度接口的四个字段。对话入口只能识别部分常见问法，长段描述或自定义格式请使用制度核对。

## Check a policy by date

Place short, complete UTF-8 `.txt` records in a dedicated collection. The following example covers a whole month, including October 31. Replace the department and business field with the exact wording in your files.

~~~text
Policy ID: TR-7
Department: Engineering
Effective from: 2026-10-01
Effective through: 2026-10-31
Lodging limit: CNY 500
~~~

In [chat](chat.md), enter `Policy TR-7, Engineering, 2026-10-31, Lodging limit`. The original field and a link to the record appear together. Five highlights identify the policy ID, department, start, end and value. Include all four inputs in each turn. A recognized policy check runs locally, even when a model is configured. An ordinary question about reimbursement can still use the configured reader. If it cites a dated policy record for an amount, ask again with all four inputs. It needs one applicable record, including when two overlapping records give the same value. For other question formats or an application that must always perform this check, use the policy interface directly.

Select **Policy check** in the workspace, run `omnimind policy TR-7 --department Engineering --on 2026-10-31 --field "Lodging limit" -c travel` or send the same arguments to `POST /api/policy` and the read-only MCP tool `kb_policy`. LampOS Agents use the same arguments with the explicitly granted `omnimind_policy` tool.

~~~json
{
  "code": "TR-7",
  "department": "Engineering",
  "on": "2026-10-31",
  "field": "Lodging limit",
  "collection": "travel"
}
~~~

`Effective from` is inclusive. End each interval with exactly one of `Effective through` (inclusive, or `open-ended`) and `Expires on` (exclusive). Use real calendar dates in `YYYY-MM-DD` format. Select the business event according to the original document. The caller supplies the date, even for a question about today.

Current, authorized documents are checked in one database snapshot. Optional `required_tags` must all match the file. A replacement retires the previous revision from consideration. Keep older effective periods as separate records in current files if you still need to query them. `created_at` is the upload time and search's `as_of` selects a historical catalog view. Neither determines which calendar rule applies.

Start every entry with the ID, put one literal field on each line and separate entries by a blank line. Keep each file in a single text segment, generally up to 1,000 Unicode characters. IDs are 2–64 ASCII letters or digits with optional separators such as `-`. Only English case is ignored in IDs. Use exact department and field names. The checker cannot infer the effect of exceptions, convert currencies, apply department hierarchies or interpret prose.

Use one department per entry. A list such as `Sales & Support`, `Sales＋Support` or `Sales｜Support` can make a check for `Support` return `invalid_record`. To cover both, repeat the record with each department's exact name. When an entry has more than one output field, prefix **each** with `Value.`. For example, put `Value.Lodging limit: CNY 500` and `Value.Check-in: 14:00` on separate lines. Query `Lodging limit` without the prefix. Leave additional conditions such as location and exceptions for manual review. Values may include a clock in `HH:MM` format, but no other colons or equals signs.

## 处理结果 · Interpreting results

| `status` / `reason` | 使用方式 · Action |
| --- | --- |
| `consistent` | 唯一适用条目，返回原文值。Use `answer` with the single citation. |
| `conflict` | 多条适用记录的值不同，同时展示出处。Compare all cited records and leave the decision open. |
| `insufficient / ambiguous` | 多条适用记录同值，需确认哪条适用。Resolve the overlap even when values agree. |
| `insufficient / not_applicable` | 编号存在，部门或日期不适用。Check the department and business date. |
| `insufficient / invalid_record` | 检查原文格式、字段完整性和切分。Inspect the matching sources, including non-text references to the same ID. |
| `insufficient / truncated` | 缩小到具体集合或标签。Narrow the search if more than six segments or applicable records match, or if the lookup reaches its candidate limit. |
| `insufficient / not_found` | 当前范围内没有对应的制度编号，正文的交叉引用不计。Check spelling and access. |

Only `consistent` supplies an answer. Reopen `citations[].evidence_id`. Each value and each entry in `scope` has its own `quote`, `quote_start` and `quote_end`. Slice the stored text using zero-based Unicode code points with an exclusive end. Two records may share the same evidence ID but have different offsets. `candidates` are leads for manual inspection. They do not establish applicability.

核验时请保留原文换行，按 Unicode 码点从零计数，结束位置不包含在引文中。两条记录可能有相同的证据 ID，要按各自的偏移回查。`candidates` 仅供人工查看。
