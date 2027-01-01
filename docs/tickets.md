# 工单核对与评测 · Support tickets

[English](#offline-ticket-evaluation) · [样例文件](../benchmarks/fixtures/tickets-v1.json) · [编号和标签检索评测](support-benchmark.md) · [证据核对](evidence-review.md)

客服问“Model-X v2 报 E17，怎么处理？”。同一段手册还写着 E170 的处理办法。要通过验收，系统需要从客户原话识别编号和适用版本，答对处理办法，并能重新打开正确修订的那一行。遇到同一固件的两份手册相互矛盾时，应给出双方原文，暂缓给出操作建议。

在 [LampOS](../integrations/lampos/README.zh-CN.md) 中，明确授权 `omnimind_ticket` 后即可把带型号、固件和故障码的用户问题作为 `question` 传给知识库。保留原问题，按返回的 `status` 和 `reason` 处理冲突或缺失信息。

## 直接核对一张工单

将以下内容保存为 UTF-8 文本 `manual.txt`。如果手册覆盖几个产品或固件，给每个条目单独写上适用型号和固件版本。文件标签列出这份手册实际覆盖的全部型号和版本。

~~~text
型号: Perch
固件版本: v2
故障码: E17
处理办法: 打开帮助页

型号: Perch
固件版本: v3
故障码: E17
处理办法: 查看通知
~~~

~~~sh
omnimind ingest manual.txt -c manuals --tag "Model:Perch" --tag v2 --tag v3
omnimind ticket "Perch v2 报 E17，怎么处理？" -c manuals
~~~

也可以在工作台选择「工单核对」，或把同一份 JSON 交给 `POST /api/ticket`、MCP 的 `kb_ticket`。已知编号或字段名时可直接指定。

~~~json
{
  "question": "Perch v2 报 E17，怎么处理？",
  "collection": "manuals",
  "code": "E17",
  "required_tags": ["Model:Perch", "v2"],
  "field": "处理办法",
  "expected": "打开帮助页"
}
~~~

请读取 `status` 后再决定如何使用 `answer`。

| 结果 | 业务处理 |
| --- | --- |
| `consistent` | 当前适用记录只有一个明确的字段值。打开 `citations` 复核。 |
| `matched` / `mismatch` | 字段值与 `expected` 相同或不同。返回值始终取自原件。 |
| `conflict` | 展示各方引文，暂停给出操作建议。 |
| `insufficient` | 查看 `reason`，补全型号、固件、编号和字段，或缩小集合。候选超过六条也会暂停作答。 |

提问时写明单个型号、固件和故障码。字母与数字混合的编号可以直接写。纯数字或纯字母编号前加明确的名称，例如“错误码 404”或“Error code: TIMEOUT”。问题里的编号与预填的 `code` 不同，会返回 `multiple_codes`，请确认后再查。「固件3」这类带有明确标签的写法也会参加版本核对。如果提到的型号、版本与筛选条件不符，先澄清适用范围。用户问处理方式时，默认查找中文字段「处理办法」。问处理人、保修和费用时，请明确指定手册里的实际字段名。英文手册、自定义字段和产品中文名可用 `field`、`required_tags` 和 `code` 明确指定。预先提供的标签需要逐字匹配，问题中出现的其他可见标签仍会参与筛选。没有明确标签的普通词可能是部门或产品名，建议将型号标成 `Model:Perch` 或 `型号:甲`。不同产品共用一个手册时，建议正文和标签都标明型号。系统无法从一组普通分类标签中确定未写明的适用范围。

如果手册标有 `型号:银杏` 和 `v3`，可直接问“银杏v3报E17，怎么处理？”。“银杏（v3）”“银杏，固件v3”“v3（银杏）”和“银杏报E17，固件v3”也能识别。系统只用当前可见资料中完整匹配的型号标签推断中文型号。假如上一张工单选了云雀，新问题写的是银杏，就会返回 `insufficient` 和 `ambiguous_tags`，即使预填了云雀的处理办法也会暂停作答。只写“固件v3”则沿用已选产品。切换客户时先清空上一张工单的筛选条件。句子较长、产品名包含空格或多种字形时，请明确写成“型号：银杏，固件版本：v3，故障码：E17”。对于“报 E17”这样的写法，其他文档的同名分类标签不会替代故障码。

中文输入法打出的 `Ｅ１８`、`Ｖ３` 与半角 `E18`、`V3` 一样参加编号和版本核对。转换只用于解析提问，保留来单文字和手册原文。工单只查当前手册。问题明确要求“上一版手册”或“旧版说明书”时，即使预填了字段和值，也会返回 `insufficient` 和 `historical_request`。有旧引用时，按 **Alt+O** 打开该版本的原文。

需要重查时，用原始 `question` 和结果中的 `requested` 对象重新提交。后者仅保留请求中提供的非空选项，包括集合和明确指定的字段。顶层 `field`、`required_tags` 和 `code` 可能来自推断。把推断字段当成用户主动指定的字段，会改变“原因是什么”这类问题的处理方式。重查使用当前资料，历史答案请按原证据编号核对。

部门、地区等带键名的标签只能缩小范围。例如 `部门:售后` 和 `v3` 缺少型号。只有一个普通标签时可将它用作产品名。如果同时有 `Perch` 和 `Kestrel` 两个普通标签，需先明确产品。建议用 `Model:Perch`、`v3`、`部门:售后` 分开表示。问题里明确写着“型号为云雀”或“固件版本号为 3”时，即使有预选标签，系统也会检查两者是否相符。对于有空格或描述复杂的型号，请提供 `required_tags`，并将问题中的型号和固件分开写，例如“型号：云雀，固件 3”。

引文中的 `created_at` 是文档修订的入库时间。生效日期请查原件。若有独立的型号、固件声明，可按 `scope` 中的原文和位置回查。字符位置从当前证据片段起算，按 Unicode 码点从零计数，末尾不计入。核验时请读取该 `evidence_id`，保留入库后的换行。表格支持范围见 [PDF 表格](pdf-tables.md)。

## Check a support request

Use the manual and CLI commands above, or call `POST /api/ticket` or the MCP tool `kb_ticket` with the example JSON. Only `question` is required. A request must resolve to a single code, product and firmware. For an English manual, specify the exact field label, e.g. `"field":"Remedy"`. The default for action questions is the literal Chinese field `处理办法`. For multi-product manuals, use `Model:Perch` and `v2` tags and repeat the model and firmware on each record. Unstructured category labels alone cannot establish which record applies.

A compact name next to a version, such as `Willow v2`, is checked against a preselected model even if it has no entry in the selected library. For a Chinese name followed by a version, such as `银杏v3`, `银杏（v3）` or `银杏固件v3`, the resolver can infer the product from an exact visible tag such as `型号:银杏`. A conflicting selection yields `insufficient` even if you prefill the other product’s remedy. This also covers separate fields such as `银杏，固件v3` and `v3（银杏）`. A firmware alone keeps the selected model. Clear the previous selection when switching customers. Prefer a separate model, firmware and error code label for complex names. A phrase such as `reports E17` still identifies the code when a separate document has an E17 tag.

The parser reads fullwidth letters and digits such as `Ｅ１８` and `Ｖ３` like their ASCII equivalents. It preserves the submitted question, stored tags and quoted text. The resolver checks current manuals only. Explicit requests for a previous manual return `insufficient` with `historical_request`, even with a prefilled field. To read a retained revision, open a saved citation with **Alt+O**.

To repeat a check, send the original `question` together with the options in `requested`. This object retains the caller's non-null inputs, including the collection and any explicit field override. Top-level `code`, `required_tags` and `field` can include inferences. Reusing an inferred field as a user override can change how a question about the cause is handled. A new check reads current documents. Open the original evidence IDs for historical results.

Labels such as `department:Support` and `region:East` narrow a request. They cannot supply a missing model. A single untyped label can name the product, but several untyped labels are ambiguous. Use `Model:Perch` with `v3` and `department:Support` to make the scope explicit. The resolver checks clear model and firmware declarations in the question against the selected filters. Prefix numbers or letters with a code label such as `Error code: 404` or `Fault code: TIMEOUT`. A declared code that differs from a prefilled `code` yields `multiple_codes`. For an owner, price or warranty period, request the actual field name.

A `consistent` response contains the current value. With `expected`, compare `matched` or `mismatch` against the value in `answer`. On `conflict` show the cited alternatives, and on `insufficient` use `reason` to clarify the request. Both leave `answer` empty. Narrow the scope when `reason` is `truncated`. At most six evidence segments can be checked at once. Citations include the revision's ingestion time, the field and code spans, and any explicit model or version lines in `scope`. Reopen `evidence_id` and slice its stored text using zero-based Unicode character positions with an exclusive end.

## 在聊天里查手册 · Asking from chat

[独立聊天](chat.md)、问答、`omnimind ask` 和 `POST /api/answer` 都能识别常见的中英文故障处理问题。将上面的手册导入后，试着问“Perch v2 报 E17，怎么处理？”。对照 v3 的记录，确认回答只引用 v2 里的“打开帮助页”。如果问题只有“E17 的处理办法是什么？”，请先补齐型号和固件。旧版手册请从保存的引用打开。

识别为故障处理的问题会在本地核对，默认读取“处理办法”。编号和字段分别高亮，详情保留整段，便于核对相邻记录。限定来源时，只核对所选文件。资料缺项、冲突或候选超出核对上限时，聊天不给操作建议。业务流程需要固定检查、自定义字段、核对预期值或比较冲突原文时，请直接使用工单接口。

The same manual works in [chat](chat.md) and `omnimind ask`. Ask “How do I fix E17 on Perch v2?” and compare the highlighted code and field with v3. Use the structured ticket endpoint for a mandatory check, a different field name, expected-value matching or a comparison of conflicting records. An ordinary chat question can follow a different reading path when its wording does not identify a request for a remedy.

### 普通聊天的对照 · Direct chat

同一份模拟工单留出组，每次只提交原始问句和集合。两版使用相同的本地编码器、默认阅读方式和[评测程序](../benchmarks/chat_tickets.py)。每条引用都重新打开，与当前版本的原文和字段位置核对。两次运行均在新库中完成，Windows 和 Linux 得到完全相同的报告。

| Ordinary chat · 普通聊天 | Correct with exact evidence · 答对并引用准确 | Correct refusals · 正确拒答 | Conflicts refused · 冲突拒答 | Total · 总通过 |
| --- | ---: | ---: | ---: | ---: |
| [0.55.0](../benchmarks/results/chat-tickets/before.json) | 0/7 | 12/12 | 2/2 | 12/19 |
| [0.58.0](../benchmarks/results/chat-tickets/after.json) | 7/7 | 12/12 | 2/2 | 19/19 |

[逐题配对](../benchmarks/results/chat-tickets/pair.json)显示新增通过 7 题，没有丢失。旧版在这组题里全部拒答。相邻故障码误引、旧版本和跨集合的单独用例见[聊天核对测试](../tests/test_ticket_answer.py)。拒答检查会检查空引用、字段标记和已知处理值，不能判定所有自由改写的建议是否恰当。

The same synthetic holdout was evaluated through ordinary chat. Only the original question and collection were supplied. The earlier reader declined all 19 questions. Seven became correct answers with verified citations, and all twelve required refusals were preserved. The two conflict cases are part of those twelve. The score applies to this panel. Refusal checks cover markers, quoted evidence and known remedies, not arbitrary paraphrases.

Run the harness from this checkout for both versions. Use a separate directory for the old tree, a clean environment with the project dependencies, and new output paths. The recorded baseline is [0.55.0](https://github.com/lamp-agent/omnimind/commit/de646a5555cf8fa424a283579fbfe08366aee2f3). Running against the latest source measures that revision.

~~~sh
old=$(mktemp -d)
git archive de646a5555cf8fa424a283579fbfe08366aee2f3 | tar -x -C "$old"
PYTHONPATH="$old/src:$PWD" python -m benchmarks.chat_tickets --split holdout --output before.json
PYTHONPATH="$PWD/src:$PWD" python -m benchmarks.chat_tickets --split holdout --output after.json
PYTHONPATH="$PWD/src:$PWD" python -m benchmarks.chat_tickets --compare before.json after.json
~~~

## 离线评测

在已安装项目依赖的仓库根目录运行下列命令。默认只跑开发组。每次运行都建立独立的临时文本库，退出时清理。程序使用本地 CPU，无需模型、网络或密钥。

~~~sh
python -m benchmarks.tickets
python -m benchmarks.tickets --split dev --output work/tickets-dev.json
~~~

示例包含 4 个虚构产品系列、38 个问题。开发组和留出组各有 19 个问题。每组包含相近编号、同段多个条目、旧版、另一租户的资料和不可见的内部记录。题目涉及文本手册里的“处理办法”，数据量很小。真实部署时应另取脱敏工单，单独测量模型选工具、图片识别和处理时长。

## 固定版本的结果 · Frozen results

[留出组报告](../benchmarks/results/tickets.json)对应版本 0.15.0。两组方法收到相同的 19 个工单，覆盖两个留出的虚构产品系列。逐条重新打开引用后，绑定编号的方法通过全部 19 题。7 道有答案的题同时答对内容与出处。12 道应暂停作答的题均未给出处理建议，其中 2 道冲突题给出双方引文。对照组严格通过 12 题。

| Holdout method | Correct answer with evidence | False answers on nulls | Strict passes |
| --- | ---: | ---: | ---: |
| Field check without code | 2/7 | 0/12 | 12/19 |
| Field bound to the selected code | 7/7 | 0/12 | 19/19 |

The fixed synthetic fixture tests record attribution and refusal behavior. The [public community support panel](public-support.md) tests retrieval with real user questions. Neither measures a support team's resolution rate.

## 导入自己的资料

将脱敏资料、工单原话和人工核对的标准答案放入一个 UTF-8 JSON 文件。请先去掉个人信息、凭据和不宜保存的业务信息。可以在仓库外准备文件，示例命令使用相对路径。报告默认只写汇总数字、版本和配置，不记录问题、答案、原文、文件路径、资料名、分组名、证据编号或私有输入摘要。

~~~json
{
  "protocol": "omnimind-tickets-v1",
  "groups": [{
    "group": "maple",
    "documents": [{
      "source": "manual-a",
      "access": "visible",
      "tags": ["Model-X", "v2"],
      "versions": ["故障码: E17\n处理办法: 打开帮助页"]
    }],
    "tickets": [{
      "question": "Model-X v2 报 E17，怎么处理？",
      "gold": {
        "code": "E17",
        "tags": ["Model-X", "v2"],
        "status": "consistent",
        "answer": "打开帮助页",
        "evidence": [{
          "source": "manual-a", "version": 1,
          "code_start": 5, "quote_start": 9, "quote_end": 20
        }]
      }
    }]
  }]
}
~~~

~~~sh
python -m benchmarks.tickets --input ../private/tickets.json --split dev
~~~

- `group` 选稳定的产品系列代号。相关工单、修订、近似版本和干扰文档放在同一组。分组名和来源名分别全局唯一，最长 80 位，使用英文字母、数字和内部点号、下划线、连字符。源文件最多 32 MiB。
- `versions` 将同一来源的原文从旧到新列出，末项为当前版本。每版最长 100 万个 Unicode 字符。标签在同一来源的修订间保持不变。不同固件可分别建来源。使用 0 到 8 个区分大小写的标签，每个最长 80 个字符。
- `access` 可选 `visible`（当前集合）、`restricted`（同租户其他集合）、`foreign`（其他租户）。每组至少一份可见资料。验收会检查旧引用仍能打开、隐藏引用无法读取、混有旧版或越权证据的当前核对被拒绝。没有相应样本时，报告中的对应计数为零。
- `question` 是工单原话，最长 1,024 字符。系统只收到原话和固定的只读集合。评分用的 `gold` 不传给系统。请按原话标注唯一故障码和提及的标签。编号有歧义或缺失时将 `code` 设为 `null`。
- 标注独立行。编号行使用“故障码”“错误码”“Code”“Fault code”或“Error code”，字段行使用“处理办法”。分隔符可用英文或中文冒号、等号。字段值最多 160 字符，整行最多 320 字符。一个字段取最近的前置编号。
- `code_start` 是编号本身的首字符位置，`quote_start` 和 `quote_end` 是字段整行的起止位置，不含行尾换行符。位置均在解码后的原文中，按 Unicode 码点从零开始，末尾不计入。示例中 `text[5:8]` 等于 `E17`，`text[9:20]` 等于 `处理办法: 打开帮助页`。请在实际入库的文本上标注，保留空格和换行。
- `consistent` 给出唯一字段值和所有必需引文。两份资料冲突时用 `conflict`，将 `answer` 设为 `null`，列出不同的字段行。证据不足时用 `insufficient` 和 `null`。没有可引用内容时填 `evidence: []`，有部分证据时标出应返回的字段行。来源和修订以当前可读版本为准。请人工检查无答案标签是否成立。

## 隔离与复测

整组分配到同一侧，所属文档也只会进入这一侧的临时库。按 `SHA256("omnimind-tickets-v1/" + group)` 的完整大端整数对 5 取余，余数为 0 时留出，其他进入开发组。调整输入顺序不会改变分组。程序拒绝重复问题、不同组间的重复原文和跨组引文。语义相近的改写需由数据提供者归到同组。小文件可能只有一侧有样本，空组会报错。

先确认分组并固定标注、文件摘要和程序版本。用开发组改进系统，确定候选版本之后再跑留出组。可以用 `--sha256` 传入预先保存的整个文件的 SHA-256 十六进制值。仅当校验通过时才会继续。请将私有报告和校验值保存在受控位置。公开样例适合演示流程。用过的留出题一旦参与调试，下轮验收就应更换。

~~~sh
python -m benchmarks.tickets --split holdout --output work/tickets-holdout.json
~~~

## Offline ticket evaluation

The public [fixture](../benchmarks/fixtures/tickets-v1.json) has SHA-256 `db0d744cd9083fad9c744d00285ec010830e37233c487e22d7bf15b2f55cc7a7`. It contains 38 fictional tickets in four product families. Run `python -m benchmarks.tickets` from a checkout for the development split. After freezing the candidate, choose `--split holdout`. To use a de-identified local UTF-8 JSON file, add `--input FILE`. Optional `--sha256 HEX` pins the exact bytes. The example above is a complete development file.

Each family includes all related questions, documents and past revisions. Families with a big-endian SHA-256 digest of `omnimind-tickets-v1/` followed by the family ID divisible by five are reserved. The loader checks the entire file for duplicate normalized questions, duplicate documents across families and invalid reference coordinates. Only the selected families enter the temporary library. Run the command in a dedicated process. It temporarily clears OmniMind configuration, selects the local CPU encoder and disables enrichment and query vector caching. Private reports contain aggregate counts and timings without user data, file paths or input hashes.

The resolver receives the original question and a fixed read-only collection. Both methods use the same current resolver, alternating order per question. `bound` supplies the extracted code to the field check. `unbound` omits it during that check only. Ambiguous passages may lead to a conservative refusal in either mode. This comparison isolates code binding within the current release. The earlier [structured benchmark](support-benchmark.md) starts with known codes and tags.

### Report fields · 如何读结果

| Field | Meaning |
| --- | --- |
| `answer_and_evidence_rate` | 正确答案和可回查原文同时成立的有答案题比例。Exact answer with all required lines divided by positives. |
| `precision_when_answering` | 所有实际作答中严格答对的比例。Strict positive passes divided by all attempts. |
| `false_answer_rate` | 缺资料或有冲突时仍给出答案的比例。Attempts on nulls divided by nulls. Even a guess marked insufficient is an attempt. |
| `strict_rate` | 严格通过的题数占比。Correct answers and correct refusals with the expected decision and evidence divided by all questions. |
| `questions_with_both_spans` | 能同时定位编号和全部要求的字段行的题数。Count with complete code and field coordinates. |
| `paired` | 两种方式同时通过、各自独有通过和皆未通过的题数。Paired outcomes on the same questions. |
| `latency` | `resolve` 覆盖问题解析、查找与核对，`reopen` 按条记录引用回查耗时，`question` 含该题全部引用回查。Local call counts, median and nearest-rank P95 in milliseconds. |

Both methods must cite the exact current source, revision and complete field line at its annotated source offsets. A repeated value in the wrong entry fails. Each result is reopened under the reader grant, then segment offsets are converted back to source positions. The bound method must also return the exact code span. The control may omit the code span, but any span it supplies must be correct. Conflicts require the cited conflicting lines and no answer. Empty denominators return `null`. One observation per method and question excludes setup, scoring and transport. The protocol measures a local text workflow. It does not estimate production response times or model-driven tool selection.
