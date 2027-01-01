# LampOS 接入 OmniMind

[English](README.md) · [两个 Agent 共用一座库，私有资料分开授权](agents/README.md)

业务系统继续通过 LampOS Agent API 调用 Agent。1.13.0 版扩展提供九个只读工具。知识库每次收到请求，都会核对实际调用者的身份和可读范围。**原话定位、工单核对和制度核对必须逐项授权**，升级不会扩大原有权限。

可用[五个售后案例](acceptance/README.zh-CN.md#五个售后案例)验收查编号、字段核对、资料冲突及同一账号下两名参与者的权限。可用[业务 Agent 实测指南](acceptance/README.zh-CN.md)检查模型能否用中文提问、检索手册、核实原文并给出证据编号。验收使用临时网关和两份合成手册，不接触生产业务账号。

一张工单只查一次手册时，可以用[业务端回执展示](../../docs/lampos-tickets.md)。[后端示例](ticket_client.py)从 Agent API 读取已提交的会话，直接显示原文、资料版本和证据编号。模型漏写编号时，客户仍可看到依据。

| 工具 | 参数 | 返回 |
| --- | --- | --- |
| `omnimind_search` | 提供 `query`、已有 `evidence_id` 或两者。可选 `collection`、`modalities`、`group_by` 和 `limit`，普通查找默认 5 条，最多 10 条。追问可传 `prior_questions` 或 `context_ids`，查附件可传 `attachment_limit` | 证据 ID、标题、版本、集合、模态、页码或时间段，以及最多 450 个字符的摘录。可选的 `attachments` 附原文引句 |
| `omnimind_evidence` | `evidence_id`，可选 `offset` 和 `related_limit`（0 至 10，默认 0） | 最多 6,000 个字符的证据内容。长段落可用 `next_offset` 继续读取。`related_limit` 大于 0 时附带 `related` |
| `omnimind_sequence` | 用 `first` 和 `then` 分别描述两个不同事件。可选 `collection`、`max_gap`（0 至 21,600 秒，默认 60）和 `limit`（1 至 5 组，默认 3） | `pairs` 中每组包含 `first` 和 `then` 两条证据、间隔秒数 `gap` 和排序分数 `score` |
| `omnimind_moments` | 一句 `query`（1 至 2,048 字符）。可选 `collection`、`max_gap`（0 至 21,600 秒，默认 3）、`min_query_score`（0 至 1，默认省略）和 `limit`（1 至 5 组，默认 3） | `moments` 中每组包含 `document_id`、`start`、`end`、`score` 和来自当前版本的原始片段引用 `segments` |
| `omnimind_quotes` | `phrase`（2 至 160 字符）。可选 `channel`、WebVTT 署名 `voice`、`match`、`collection`、`required_tags`、`evidence_ids`、`limit`（1 至 5，默认 5） | `status`、`truncated` 和 `hits`，每条保留原话、证据 ID、版本、起止秒数和字幕中明确标注的姓名 |
| `omnimind_lookup` | 完整编码 `code`，可选 `collection`、`required_tags` 和 `limit`（1 至 10，默认 5） | `hits` 中包含当前证据 ID、原文及字符位置，`truncated` 标明结果是否截断 |
| `omnimind_review` | 指定 `evidence_ids`，按 `field` 核对字段（可附 `code` 和 `expected`），或用 `question` 复核原始音画（可附 `require_channels`）。可选 `collection` 和 `required_tags` | 核对结果 `status`、引用 `citations`、缺少依据的 `missing_ids` 和有依据的音画回答 `answer` |
| `omnimind_ticket` | 工单原话 `question`，可选 `code`、`field`、`expected`、`collection` 和 `required_tags` | 对应型号、固件版本和故障码的字段值、核对状态、原因及引用 |
| `omnimind_policy` | 制度编号 `code`、部门 `department`、业务日期 `on` 和字段名 `field`，可选 `collection` 和 `required_tags` | 唯一适用条目的字段值、核对状态、原因、生效范围及引用 |

比较不同文档时，可以调用 `omnimind_search` 并传入 `{"query":"保修期限","group_by":"document","limit":3}`。返回最多三份文档，每份保留排名最高的匹配片段。省略 `group_by` 或传 `"evidence"` 时，同一文档可返回多个匹配页或片段。两种模式都可搭配已授权的证据 ID、集合和模态筛选。

九个工具的每条证据都带有随机生成的 `document_id`，即使标题相同也能区分不同文档。它标识一个具体版本，修订后会变化。引用片段、展开原文和相似检索都要使用 `evidence_id`，不能用文档 ID 代替。

### 一次调用核对工单或制度

两个工具都只查当前授权范围内的现行资料。分别授予所需工具即可，无需额外授予查编号或复核工具。可用 `collection` 限定集合，用 `required_tags` 指定 1 至 8 个必须全部匹配的标签。可选条件不用时请省略。已明确指定的范围要保留，查不到时避免自动放宽。

例如，手册标签是 `model:Maple` 和 `v2`。用 `omnimind_ticket` [核对这张工单](../../docs/tickets.md)，只需一次调用。

```json
{"question":"Maple v2 报 E17，怎么处理？","collection":"published-manuals"}
```

用[工单卡片](../../docs/lampos-tickets.md#select-the-same-records)显示这次查询时，在 `TicketTurn` 中也指定 `collection="published-manuals"`，让 Agent 只传 `question` 和 `collection`。只有属于 E17 的“处理办法”可以作答。若 E17 只写了现象，下一条 E18 的处理办法不能拿来填补。核对其他字段时传入原文字段名 `field`。要验证拟采用的值，可以加 `expected`。若返回 `mismatch`，请引用实际查到的值、原文和 `evidence_id`。

用 `omnimind_policy` [核对制度](../../docs/policies.md)时，部门和字段名按原文填写。将 [travel.txt](../../examples/policies/travel.txt) 导入 `published-manuals` 后，以下查询会返回 320 元。把日期换成 2026-10-08，结果为 420 元。[业务后端示例](../../docs/lampos-policies.md)会核对 Agent 采用的条款。用下面这组参数时，`PolicyTurn` 也要传 `collection="published-manuals"`。

```json
{"code":"TR-7","department":"研发部","on":"2026-10-07","field":"住宿上限","collection":"published-manuals"}
```

按业务日期 `on` 判断制度是否适用，导入时间不参与判断。制度原文须为完整的单片段文本文件。只有唯一一条适用时才给出答案，引用中的 `scope` 列明部门与日期依据。多条同时适用且值不同会返回冲突，值相同也会提示范围不唯一。

两个工具遇到 `conflict` 或 `insufficient` 时，`answer` 都为空。请展示冲突引文或追问缺失条件。超过六个匹配片段时，`reason` 为 `truncated`，需要进一步限定范围。

### 查找产品编码并核对手册

假设手册带有标签 `model:Maple`，其中一行写着 `SKU: SKU-209`。先用完整编码调用 `omnimind_lookup`。

```json
{"code":"SKU-209","collection":"published-manuals","required_tags":["model:Maple"]}
```

编码共 2 至 64 个字符，由英文字母和数字组成，中间可用 `-`、`_`、`.`、`/` 分隔。检索忽略字母大小写，查 `SKU-209` 时不会命中 `SKU-209/2`。可提供 1 至 8 个不同的标签，文档必须逐一精确匹配。若 `truncated` 为真，先缩小范围再判断全部匹配结果是否一致。

从结果中选出 1 至 6 个不同的 `evidence_id`，沿用原来的编码、集合和标签调用 `omnimind_review`。

```json
{"evidence_ids":["<evidence_id>"],"collection":"published-manuals","required_tags":["model:Maple"],"code":"SKU-209","field":"SKU","expected":"SKU-209"}
```

同一段文字可能包含多个条目。例如，E17 未写处理办法，E18 写着“复位”。传入 `code` 指定 E17，系统会将 E17 的处理办法标为证据不足。编号仅出现在识别或描述文字中，或字段归属不明确时，请回看原件。只需核对字段、不涉及特定编号时可以省略 `code`。

字段核对会读取文本或 PDF 片段中独立完整的行。引用包含原文 `quote`、字段值 `value` 和原文在片段中的字符范围 `[quote_start, quote_end)`。传入 `code` 时，引用还会标出原文中的编号 `code` 和位置 `[code_start, code_end)`。两组位置均按 Unicode 码点计数，从零开始，结束位置不计入。请先看 `status` 再采用字段值。

- `matched` 或 `mismatch` 表示各处取值一致，并给出与 `expected` 的比较结果。省略 `expected` 时，取值一致返回 `consistent`。
- `conflict` 表示取值有冲突，应列出各个值及其来源。
- `insufficient` 表示证据不足，可查 `missing_ids` 确认缺口。

如需核对原始音画，可单独调用 `{"evidence_ids":["<图片证据ID>"],"question":"面板是什么颜色？"}`，省略 `code`、`field` 和 `expected`。媒体提问可用 `require_channels` 指定必须覆盖的样本类型，从 `audio`、`frame`、`image`、`pdf` 中选择一项或多项，不能重复。例如，`{"evidence_ids":["<视频证据ID>"],"question":"提示音与闪光是否同时出现？","require_channels":["frame","audio"]}` 要求同时核对画面和声音。样本或引文不足时请留意 `insufficient`。

此模式默认关闭。启用时由运营方配置[复核模型](../../docs/perception.md)，为 OmniMind 服务设置 `OMNIMIND_AGENT_MEDIA_REVIEW=1`，并在相应的知识授权中允许媒体复核。模型会收到问题和选中的图片、PDF 页面、音频或视频采样。返回 `observed` 时，`answer` 是模型的观察，引用里的 `reviewed` 标明实际查看的内容。应核实观察结果，遇到 `insufficient` 时应说明证据不足。启用前请确认媒体处理和模型推理总耗时能控制在清单规定的 60 秒内。

两个工具只使用当前版本。选中证据只要有一条已过期、不可读或不符合筛选条件，整次复核就会返回 422。请在原筛选范围内重新查找有效证据。

### 带上文问题追问

用户追问入口却省略场馆名称时，可向 `omnimind_search` 传入 `{"query":"入口在哪？","prior_questions":["附近有哪些博物馆？","枫叶美术馆在哪？"],"limit":5}`。

业务方按从早到晚的顺序选取 1 至 3 条用户问题。须先获准读取和转交这些问题，且参与者、权限和集合都未改变。否则请用本轮问题重新查找。请勿传入助手答复、系统消息或工具输出。服务每次都重新核验当前可读范围，无法根据文字确认作者或许可。

各条问题不能为空。逐条去掉首尾空白后，先放本轮问题，再按从近到远的顺序加入此前问题，用 `\n` 分隔，含换行最多 2,048 个字符。仅可另传 `collection` 和 `limit`（1 至 10 条，默认 5）。传入 `null`、空数组、`context_ids` 或其他选项均会被拒绝，即使其他选项取默认值也一样。

前两条优先保留本轮命中，再按合并问题的排名去重加入片段，最后用本轮剩余结果补齐。每条命中保留原始 `evidence_id`，另附 `question_rank`（本轮排名）和 `history_rank`（合并问题排名）。排名从 1 开始，未命中为 `null`。`limit` 为 1 或 2 时只检索本轮问题，`history_rank` 为 `null`。

此选项仅用于检索。

### 限定上轮资料追问

向 `omnimind_search` 传入 `{"query":"北门入口","context_ids":["<指南的 evidence_id>","<平面图的 evidence_id>"],"limit":3}`。每份资料选一个当前版本的 `evidence_id`，用 `document_id` 区分同名资料和不同版本。检索范围覆盖这些版本内的所有片段，因此可凭第一页的证据查到第二页。结果仍是原有的 `hits`，请核实并引用新命中的证据编号与位置。

查询文字不能为空。请提供 1 至 6 个互不重复的非空编号，每个最长 128 个字符。可另传 `collection`、`limit`（1 至 10 条，默认 5）和 `include_other_sources`。请省略 `group_by`，即便取默认值也会被拒绝。传入 `null`、空数组、同一来源的多个编号或混用其他筛选条件，都会使请求失败。

如果追问可能涉及其他资料，可传入 `{"query":"门票价格","context_ids":["<指南的 evidence_id>"],"include_other_sources":true}`，同时查询相同授权和集合范围内的其他来源。仅扩展查询会在命中中附加 `context_rank`（所选来源内排名）和 `global_rank`（本次授权范围内排名）。排名从 1 开始，`null` 表示该路未返回此片段。两路都命中时只展示一次，保留两个排名。

省略开关或传入 `false` 时仅检索选中资料。开关仅接受 JSON 布尔值，即便传入 `false` 也需要有效的 `context_ids`。引用失效时请勿自动打开开关重试。

每次调用都会核验全部编号。任一引用不存在、无权访问、已被新版本替换或不属于指定集合时，整次请求失败。请重新确认有效引用，保留范围限制，避免自动扩大到全库检索。从 1.6.x 升级时，先部署服务，再更新扩展清单，沿用已有工具授权。

### 按 PDF 页查找

向 `omnimind_search` 传入 `{"query":"展馆平面图","group_by":"page","limit":3}`，最多取回三个不同页面。查询文字不能为空，可另设 `collection` 和 `limit`（1 至 10 页，默认 5）。请省略 `evidence_id`、`modalities`、`attachment_limit` 等其他条件。从 1.5.x 升级时，先部署服务，再更新扩展清单。工具路径和授权不变。

同一份 PDF 可命中多页，每页保留一个真实片段。用片段的 `evidence_id` 调用 `omnimind_evidence` 核实原文，引用时注明标题、版本和页码 `page`。

`page_ranks` 依次显示段落、整页词频、额外图文索引的排名，从 1 开始，`null` 表示该项没有提供排名。`page_views_indexed` 为已完成额外索引的页数，`page_count` 为本次授权范围内可检索的总页数。额外索引覆盖全部页面后才参与排序。排名无法说明段落内容是否属实。

### 查找命中文档全文中的附件

向 `omnimind_search` 传入 `{"query":"石英展","limit":1,"attachment_limit":3}`，可查到一份展览指南及其明确绑定的最多三份媒体资料。这个模式要求非空文字查询，可另传 `collection`、`limit`（1 至 20 份文档，默认 5）和取值为 `"document"` 的 `group_by`。请省略 `modalities`、`evidence_id` 等其余筛选条件。省略 `attachment_limit` 时仍只返回 `hits`。

`hits` 保留每份文档的一条命中引用。所有命中共享 1 至 10 个附件名额，`attachments` 排除已在 `hits` 中出现的文档，可能为空。即便命中首段，也能找到同版文字或 PDF 后文绑定的图片。每条附件可带最多 256 个字符的媒体描述。用 `seed_id` 找到命中片段的 `evidence_id`，用 `binding.text_id` 核对实际引用的片段，用 `binding.media_id` 核对媒体。`anchor_pos` 是从零开始的片段序号，`anchor_page` 是可用时的页码。`anchor_text` 最多保留 256 个 Unicode 码点，若 `anchor_truncated` 为真，可按下方方法核实完整范围。

### 从文字找到关联媒体

用 `{"evidence_id":"<片段ID>","related_limit":3}` 调用 `omnimind_evidence`，可以同时取得原片段和最多三条关联引用。省略 `related_limit` 或传 0 时不查询关联，仍然只返回 `evidence`。正整数会在同一层增加 `related` 列表，可能为空。每条关联引用保留原有引用字段、最多 256 字符的摘录和最多八条 `links`。请求中的 `offset` 只作用于主片段。

**只有带 `binding` 的引用才代表人工明确绑定。** 其余结果可能由共享词或相邻位置推断而来，请把它们当作线索，核实原文后再引用。直接绑定排在前面，双向返回同样的 `binding`，例如 `{"text_id":"abc","media_id":"def","start":3,"end":5}`。位置是相对于完整片段文字的 Unicode 码点偏移，从零开始，含起点、不含终点。在 `A📷 北厅 blue` 中，这个范围选中“北厅”。音视频时间仍用 `start_seconds` 和 `end_seconds` 表示。

用关联项的 `evidence_id` 再次调用 `omnimind_evidence` 即可展开。若从媒体反查对应文字，可将 `binding.text_id` 作为 `evidence_id`，将 `binding.start` 作为 `offset`。每次请求都会重新核对当前授权。直接绑定仅在同一集合的两个当前版本之间生效。历史引用仍可按权限展开，但不返回关联项。运营方可通过单独的写权限[维护关联](../../docs/bindings.md#中文说明)。九项 Agent 工具均为只读。

### 查找连续事件

查询事件顺序时，联调视频可用 `{"first":"red","then":"blue","max_gap":0.5}` 查找先出现红色、再出现蓝色的片段。两个片段来自同一份音频或视频的同一当前版本，间隔从第一段结束算到第二段开始。每个版本最多返回一组。引用时分别列出两条 `evidence_id` 和各自的 `start_seconds`、`end_seconds`。摘录超过 450 字符时，可用 `omnimind_evidence` 分别展开。空结果只代表未找到符合条件的组合。同一时间窗内或时间窗重叠的两个事件无法组成一对。

### 查一段会议原话

把[会议字幕](../../examples/meeting/briefing.vtt)导入 Agent 可读的集合。在 Agent 权限和实际参与者的授权中加入 `omnimind_quotes`，需要展开原文时同时授予 `omnimind_evidence`。业务系统继续调用 LampOS Agent API。下面是 Agent 传给工具的参数。

~~~json
{"phrase":"周四能交海报","voice":"顾言","channel":"subtitle"}
~~~

如果独立 WebVTT 字幕中只有一条符合署名和原话的结果，业务后端可以[核对两次工具回执](../../docs/lampos-quotes.md)，直接展示完整原句、时间和证据编号。这样即使 Agent 漏写了交付条件，用户仍能看到原话。

第 1 至 4 秒中，林岚问能否交海报，顾言回答周四交初稿、周五定终稿。两个人都用了“周四能交海报”这几个字。保留姓名筛选，用返回的 `evidence_id` 展开原句，再核对交付范围。署名来自字幕，不能据此验证本人身份。

可选字段不用时请省略。简繁通查时可加 `"match":"han"`，引用时保留返回的原字形。指定的 `evidence_ids` 必须全部来自有权访问的当前版本并带有时间。若 `truncated` 为真，先缩小范围。结果为空只表示没有找到匹配的定时文本，请保留原有筛选条件。[核对原话和时间范围](../../docs/moment-quotes.md#音视频原话定位)。

### 查找音频和视频片段

用户只提供一句描述时，可调用 `omnimind_moments`。例如，在联调视频中查询 `{"query":"red then blue","max_gap":0.5}`。每个候选时间段可以由同一份音频或视频的一个或多个片段组成。外层 `start` 和 `end` 是从文件开头算起的秒数，`max_gap` 限制相邻匹配片段的间隔。每段保留各自的 `start_seconds`、`end_seconds`、`evidence_id` 和最多 256 字符的摘录。需要继续读取时，将该片段的 `next_offset` 作为 `omnimind_evidence` 的 `offset`。

1.3.1 版为 `omnimind_moments` 增加了可选参数 `min_query_score`，不传时行为与以前一致。它只接受 0 至 1 之间的有限数值。例如 `{"query":"red then blue","min_query_score":0.4}` 会在当前授权和筛选范围内，用**完整问句**检索音视频片段。如果最佳向量相似度低于 0.4，整次查询返回 `{"moments":[]}`。达到或超过 0.4 时，保留原有候选结果，即使其中某个时间段或片段自身的分数低于 0.4 也会保留。0.4 只是示例，不能直接套用到其他知识库。请使用自己的资料、查询样本和实际编码模型校准阈值。

**即使所问事件从未发生，仍可能返回相似片段。** 分数只用于候选排序，不能作为事件发生概率。确认事件前，请核对原始片段或可靠的转写资料。暂时无法核实时，请明确说明这只是可能匹配的片段，并给出时间范围。

`omnimind_search` 的命中项和 `omnimind_evidence` 展开的证据包含 `version`、`is_current` 和 `retired_at`。要确认工单、制度或核对结果里的旧引用是否仍适用，先用 `evidence_id` 调用 `omnimind_evidence`。搜索返回当前版本，历史引用仍指向当时使用的内容。若 `is_current` 为 `false`，Agent 应明确标注这是历史资料，并重新检索当前版本后再回答时效性问题。

可以用文字查找媒体，也可以用已授权片段寻找相似资料。图片、音频和视频片段能提供哪些描述，取决于入库时启用的 OCR、转写、描述模型和向量模型。插件不提供上传、文件路径访问、网址抓取或写入能力。返回值不会包含原文件、内部路径字段和任意元数据。

## 1. 准备一份可验证的授权

先在测试环境准备一份合成手册，放入知识库租户 `helpdesk` 的 `published-manuals` 集合。为测试人员开一个单独会话。

可以用仓库自带的参观手册核验。激活虚拟环境，在 OmniMind 项目根目录的独立开发终端执行以下命令。服务端与导入端要使用相同的 `OMNIMIND_HOME` 绝对路径和编码器。PowerShell 下前两行分别改为 `$env:OMNIMIND_HOME = Join-Path $PWD ".omnimind-lamp-demo"` 和 `$env:OMNIMIND_TENANT = "helpdesk"`。

```sh
export OMNIMIND_HOME="$PWD/.omnimind-lamp-demo"
export OMNIMIND_TENANT=helpdesk
omnimind ingest examples/library/field-guide.md -c published-manuals
omnimind search "Tide sound exhibit" -c published-manuals
```

搜索结果应包含“二层北厅”。用 `omnimind status` 确认租户为 `helpdesk`。若已配置 `OMNIMIND_ACCESS_FILE`，命令行将按 `OMNIMIND_TOKEN` 对应的授权决定租户。此时请由具有该集合写入权限的导入进程执行入库。只读插件不需要这个令牌。

将 [bridge.example.json](bridge.example.json) 复制到项目之外，如 `/etc/omnimind/lamp.json`。按实际身份设置 `grants`。每条规则精确匹配以下六项，未命中则拒绝。多位用户分别配置。

| LampOS 身份字段 | 示例 | 含义 |
| --- | --- | --- |
| `tenant_id`、`app_id` | `app.support`、`support` | 业务租户和所属应用 |
| `agent_id` | `manual-expert` | 可调用工具的 Agent |
| `user_id` | `customer-42` | 会话归属账号 |
| `actor_id`、`actor_type` | `customer-42`、`HUMAN` | 实际发起本轮请求的人或程序 |

`kb_tenant` 和 `collections` 指定允许读取的知识库租户和集合，模型无法通过工具参数修改。群聊只绑定允许向整组成员披露的资料。已进入会话的内容不会因撤销权限而自动删除。

每条授权可以单独限定工具。例如，售后 Agent 只需查编号和核对原文字段，可在对应的授权对象中加入以下两项。

```json
{"tools":["omnimind_lookup","omnimind_review"],"media_review":false}
```

`tools` 是完整的允许名单，填写已发布的工具全名，不能重复。空数组禁用全部工具。省略该项时，只允许原有六个工具，其他授权检查仍生效。`omnimind_quotes`、`omnimind_ticket` 和 `omnimind_policy` 必须显式列出。如果还需要保留原有工具，也请一并列入。只需工单和制度核对时，在对应的授权对象中加入以下配置。

```json
{"tools":["omnimind_ticket","omnimind_policy"]}
```

显式列出工具时，媒体提问必须同时满足四个条件，列表包含 `omnimind_review`、授权设为 `"media_review": true`、服务总开关已开启、复核模型已就绪。旧规则若未设置这两项，沿用服务总开关。单独设置 `"media_review": false` 即可禁止媒体提问，仍允许核对原文字段。所有调用都要通过身份和集合权限检查。

个人 Agent 需要单独审批的服务入口和配置。授权里省略 `app_id`，使用个人租户，`actor_type` 设为 `HUMAN`，`actor_id` 与 `user_id` 相同。Runtime 配置中省略 `allowed_app_ids`，创建者用个人管理身份按 `?agent_id=...` 安装。

## 2. 启动知识库服务

1. 把 `origin` 设为外部 HTTPS 入口，末尾不带路径或斜杠。HTTP 限本机回环开发。反向代理只向 Runtime 开放所需的 POST 路径。统一前缀为 `/integrations/lampos/`，后接 `search`、`evidence`、`sequence`、`moments`、`lookup`、`review`、`ticket` 或 `policy`。远程部署请设置 `OMNIMIND_ACCESS_FILE`，专供插件使用的实例可让它指向内容为 `{"tokens":[]}` 的文件以关闭普通数据 API。未配置时只接受本机回环访问。
2. `jwks_file` 指向可信的 LampOS 服务**公钥**文件，使用相对路径时以配置文件目录为准。Runtime 公钥需要包含 `iss=spiffe://lamp/svc/runtime`、`kid`、`kty=OKP`、`crv=Ed25519` 和 base64url 编码的 `x`。签名私钥留在 LampOS。
3. `OMNIMIND_LAMP_CONFIG` 指向步骤 1 保存的本地 JSON。用部署系统给 OmniMind 和 LampOS Runtime 注入同一个独立的 `OMNIMIND_LAMP_HMAC`，建议使用至少 32 个随机字节编码成的文本。业务应用密钥仅在业务后端管理。
4. 按[主项目说明](../../README.md)启动 OmniMind，指向放有手册的知识库。更改 `grants` 后原子替换完整的授权文件。同一会话的下一次检索或展开会重新核对授权，已开始的请求沿用原授权快照。文件丢失或格式错误时，服务返回 503，直到恢复有效配置。修改外部入口地址、公钥或签名密钥后，需重启所有服务实例。轮换签名公钥时，先让验证方同时信任旧公钥和新公钥。

接入层校验 HTTP 原始请求体的签名，以及与具体目标地址、工具、会话和 Agent 绑定的短时凭证。代理转发须保留原始正文和签名相关请求头。各主机保持时钟同步。

## 3. 安装扩展并发布业务调用

### 创建手册助手

以下示例使用 [LampOS 的 Agent API](https://github.com/lamp-agent/lampos/tree/366ac20b255fabe5bb7c7596908f32ecfbc36987)。先在 LampOS 的 `support` 应用授权名单 `allowed_agent_ids` 中加入 `manual-expert`。使用静态配置时，修改 `tenant_apps` 中对应的应用。Runtime 端点的同名名单决定谁能调用工具，单独修改它仍可能在创建 Agent 时收到 403。

已有可用的 Agent 时，沿用它的 ID 和指令，跳到安装步骤。首次试用可在独立测试应用里创建一个对该应用用户可见的助手。由受信任的业务后端使用管理身份提交 `POST /v1/agent-api/agents`，请求类型为 `application/json`。设置 `X-Lamp-App-Key`，将 `X-Lamp-User-ID` 和 `X-Lamp-Actor-ID` 设为实际发布者的身份。密钥留在业务后端。

```json
{
  "agent_id": "manual-expert",
  "visibility": "PUBLIC",
  "archetype": "TASK_SPECIALIST",
  "version": {
    "system_prompt": "先用 omnimind_search 查手册，再用 omnimind_evidence 按 evidence_id 打开原文。引用原文、版本和完整证据编号。找不到依据就说明缺少什么。",
    "harness_defaults": {"max_recent_turns": 1, "max_steps": 5, "max_run_tool_calls": 4}
  }
}
```

创建成功返回 201。若业务应用需要按编号区分公开手册和不同部门的私有备注，参照[双 Agent 示例](agents/README.md)选择另一份清单。

### 安装完整扩展

先复制 [runtime.example.yaml](runtime.example.yaml) 和 [lamp-extension.yaml](lamp-extension.yaml)，在副本中将九个示例网址换为正式的 `origin` 加各自的路径。同步更新允许的应用和 Agent 标识。把目标服务项合并到 Runtime 的 `remote_tools.endpoints` 后部署。

由业务后端通过 LampOS 的应用管理身份发送以下请求。沿用平台规定的应用与操作者身份请求头，正文直接发送扩展清单的完整 YAML。

```http
POST /v1/agent-api/plugins/install?app_id=support
Content-Type: application/yaml
```

通过 `GET /v1/agent-api/plugins?app_id=support` 查询安装记录。按需授予 Agent 清单中的工具权限。

升级到 1.13.0 时，先部署新版 OmniMind。在反向代理和 Runtime 中加入 `/integrations/lampos/quotes`，再安装九项工具的清单。启用原话定位时，在 Agent 权限和实际参与者对应的知识库 `tools` 名单中同时授权。原有授权继续生效。从早于 1.12.0 的版本升级，还需添加 `/integrations/lampos/ticket` 和 `/integrations/lampos/policy` 路径。

从 1.10.x 升级时，请更新清单以使用 `require_channels`，开启媒体模型前逐条检查媒体权限。从 1.9.x 升级时，还要让 Agent 在查编号后沿用同一编号核对字段。

从 1.8.x 升级时，还需在反向代理和 Runtime 中加入 `/integrations/lampos/lookup` 和 `/integrations/lampos/review`。更早的版本请对照 Runtime 配置示例核对全部路径，包括 `sequence` 和 `moments`。

### 提问并核对结果

由业务后端向 `POST /v1/agent-api/agents/manual-expert/messages` 提交以下 JSON。沿用应用密钥，把两个身份请求头换为实际账号和参与者，本例均为 `customer-42`。每次新建测试会话时换一组标识，提交前保存请求。

```json
{
  "external_session_key": "guide-demo-01",
  "external_message_id": "guide-question-01",
  "upsert_session": true,
  "topology": "GROUP",
  "text": "潮汐声音展在哪里？请查手册并核实原文，给出版本和证据编号。"
}
```

1. **202 表示已受理。** 保存回执中的 `run_id` 和 `session_id`。若 `duplicate` 为真，查回原请求。提交超时后先核实状态，避免重复发问。
2. 使用同一账号和参与者限时轮询 `GET /v1/agent-api/runs/{run_id}`。若运行失败、等待审批或超时，先处理该状态。运行状态为 `COMPLETED` 后，读取 `GET /v1/agent-api/sessions/{session_id}/events?limit=100`，按本次运行核对工具请求、对应结果和最终回复。长会话需继续翻页。
3. 示例手册中的答案为“二层北厅”。核对检索命中与展开原文的 `evidence_id`、版本及引句。只有模型回复而缺少对应的工具记录时，不要标为已核实。[工单](../../docs/lampos-tickets.md)和[制度](../../docs/lampos-policies.md)另有专用的回执读取示例。

### 更新与解绑

在同一知识库租户、集合和来源标识下发布修订。让 Agent 重新检索，再用 `omnimind_evidence` 读取已保存的旧编号。新检索应指向新版，仍保留且可读的旧版应显示 `is_current=false`。工具返回证据片段及其位置。查看原始 PDF 或播放音视频，请用有权限的工作台账号打开相应版本的资料。[修订验收](../../docs/shared-library.md#验收修订和撤权)列出了多端核对步骤。

仅停用一名参与者或一个 Agent 时，从知识库配置中移除对应的 `grants` 条目，原子替换文件，复查新检索和已保存的引用。已返回的会话内容会保留。要为**整个应用**卸载完整扩展，由应用管理身份调用 `DELETE /v1/agent-api/plugins/omnimind?app_id=support`，再查询安装记录。卸载不会删除知识库资料或授权文件。

## 4. 分层验收

在 OmniMind 项目中安装开发依赖后执行以下测试。

```sh
python -m pytest -q tests/test_lampos.py
```

将 `BRIDGE` 设为本目录绝对路径，从 **LampOS 源码目录**执行下列命令，使用目标平台的 Go 解析器验证清单。这个步骤不会安装插件，也不会连接远端。

```sh
go run -mod=readonly "$BRIDGE/check_manifest.go" "$BRIDGE/lamp-extension.yaml"
```

### 跨语言联调

可选的 [Go 测试客户端](smoke/main.go) 使用当前 LampOS 源码中的运行时身份组件和 HTTP 工具调用实现，对接 [Python 测试服务](smoke/serve.py)。脚本会创建临时 SQLite 索引，写入合成手册、制度条目、PDF、图片和视频，并且只在本机回环地址临时监听。测试密钥在本次运行中生成，无需上线、真实凭据或外部模型。部署请使用示例的副本，以便仓库保留原始测试配置。

准备好安装了 OmniMind 依赖的 Python 环境、LampOS 源码和 Go 模块依赖后，在 **LampOS 源码目录**执行。`BRIDGE` 指向本目录绝对路径，`PYTHON` 指向已安装依赖的解释器绝对路径，Windows 通常为 `.venv\Scripts\python.exe`。

```sh
go run -mod=readonly "$BRIDGE/smoke/main.go" "$PYTHON" "$BRIDGE"
```

成功时应看到 **23 行 PASS**。前 15 项覆盖授权检索、证据展开、图文关联、文档分组、追问、PDF 页码和视频时段。接下来 5 项核对授权、固件对应的工单、指定日期的制度和应当拒答的情形。最后 3 项检查字幕授权、同一句话在不同署名下的时间，以及不匹配或已停用的字幕。测试完成后会关闭临时服务。

### 三个 MCP 会话和 LampOS 共用一个库

先用 `PYTHON` 对应的环境安装同一版本的 OmniMind。在刚才的 LampOS 源码目录运行以下命令。

~~~sh
go run -mod=readonly "$BRIDGE/smoke/main.go" "$PYTHON" "$BRIDGE" --shared
~~~

编辑者通过工作台使用的 HTTP 接口把 `ALD-77` 的开放时间从 10:00 改为 11:00。三个独立授权的 MCP 进程应读到同一份更新，均不能打开内部版本。撤销其中一个授权后，另外两个会话仍能打开新旧引文。随后 LampOS 运行时向同一服务查询，应只命中新版，并能按编号读回两版原文。成功时有一行 PASS。这一步检验 MCP 协议和 LampOS 的工具接入。上线前还需在各客户端核对实际配置。

### 业务验收

运行 [Agent API 本机核验](agents/README.md#本机核验)，在独立的临时应用中分别安装完整扩展和双工具示例。前者回查两条字幕引用，后者用六次会话验证共享与私有手册。两组检查都用本地脚本选择工具。

从业务 Agent API 提问手册里的具体问题，检查工具是否被调用、证据 ID 和版本是否对应原文，有页码或时间段时一并确认。用示例手册可以提问“潮汐声音展在哪里？”，预期回答为“二层北厅”。使用另一个未获授权的参与者重复测试，确认不能看到手册。查看安装清单只验证注册成功，远程服务是否正常仍需实际调用。

下表列出 OmniMind 返回给 LampOS Runtime 的状态。业务端发消息时可能已收到 202，随后才在运行记录中看到工具调用失败。

| 工具请求状态 | 核查内容 |
| --- | --- |
| 401 | Runtime 公钥、请求体签名、外部地址、时钟和工具名称 |
| 403 | 应用、Agent、用户、实际参与者、知识集合和工具的授权。若按问题复核音画，还需检查运营方是否已开启该功能。 |
| 413 | 请求体超过 16 KiB |
| 422 | 工具参数无效，或证据无法读取。LampOS 可尝试更正输入。普通 REST API 仍使用 404 表示证据不可用。 |
| 429 | 已达到[本授权范围的请求频率或并发上限](../../docs/usage.md)，按 `Retry-After` 指示等待。 |
| 503 | 授权文件不可用、信任配置与启动时不一致，或模型处理不可用 |
