# 查编号与核对原件 · Lookup and review

[English](#lookup-and-review) · [离线演示](support-demo.md) · [工作台与 Agent 共用资料](shared-library.md) · [工单核对](tickets.md) · [逐字定位](moment-quotes.md) · [证据区域](regions.md) · [合成工单评测](support-benchmark.md)

客户说 Model-X 运行 v2 时出现 E17。客服要先排除 E170 和其他固件的说明，再核对手册和速查表是否给出了同一个处理办法。运行 `omnimind demo` 可以在临时库里看完整过程。

## 用自己的手册试一次

准备 `manual.txt`，把每个要核对的字段写成独立一行。导入时给文件打上型号和固件标签。工作台选择「查编号」，填入 E17 和标签 `Model-X, v2`。勾选片段后输入「处理办法」，预期值可留空。结果里点开任一条引文即可查看出处。

~~~text
故障码: E17
处理办法: 打开帮助页
~~~

~~~sh
omnimind ingest manual.txt -c manuals --tag Model-X --tag v2
omnimind lookup E17 -c manuals --tag Model-X --tag v2
omnimind review EVIDENCE_ID -c manuals --tag Model-X --tag v2 --code E17 --field 处理办法 --expected 打开帮助页
~~~

将 `EVIDENCE_ID` 换为上一步返回的 `evidence_id`。一次可传入 1 至 6 个不同 ID。两次都带齐标签。标签区分大小写，文件必须满足全部标签。产品固件 v2 与系统记录的文档修订号 `version` 相互独立。重新发布同一来源后，仍有权限的人可回看保留的旧引用。整组选项中只要有一条已过期、无权读取或标签不符，核对就会失败，需要重新查询。

## 一个片段里有多个故障码

查编号时，原文、OCR、转写和描述文字都可以提供线索。查看 `match_source`，遇到 `derived` 请回看原件。核对字段时，把查到的编号通过 `--code` 或请求中的 `code` 一并传入。服务只在原生文字中查找同一条目的编号和字段。工作台会在核对字段时带上本次查询的编号。

~~~text
故障码: E17
现象: 黄灯
故障码: E18
处理办法: 复位
~~~

在这段文字中核对“处理办法”是否为“复位”，传入 E17 会得到 `insufficient`，传入 E18 才会得到 `matched`。调换两个条目的顺序不影响结果。同一编号下有多个不同值时，结果为 `conflict`。只核对普通字段也可以省略 `code`，但一个片段内识别出多个不同编号时需指定编号。

- 建议使用“故障码: E17”“编号: E17”“SKU: SKU-209”或“Error code: E17”这类独立行。含数字的独立编号如 `E17`、标题如 `## E17` 也可使用。只含字母的编号请加上明确的标签。
- 同一条目的字段应紧接在编号下方，每行一个键值对。空行、其他编号、普通段落和章节标题会中断关联。编号与字段必须在所选片段内同时完整出现，不跨片段、页面或字幕拼接。
- 用竖线或制表符分隔的表格，请把编号和带字段名的值写在同一行，如 `| E17 | 处理办法: 复位 |`。纯文本表格如果仅在上一行标出字段名，请人工核对。具有明确行列关系的单页原生 PDF 可用[表格版面核验](pdf-tables.md)。
- 引文中的 `code` 保留编号原文的大小写。`code_start` 和 `code_end` 定位编号，`quote_start` 和 `quote_end` 定位字段原文。位置均从证据片段开头按 Unicode 码点从零计数，不含结束位置。

## Lookup and review

| Action | HTTP | MCP | LampOS |
| --- | --- | --- | --- |
| Locate a code | `POST /api/lookup` | `kb_lookup` | `omnimind_lookup` |
| Check selected evidence | `POST /api/review` | `kb_review` | `omnimind_review` |

Send this lookup body. The same arguments work over the two tool interfaces. Supply identity through the configured client grant.

~~~json
{"code":"E17","collection":"manuals","required_tags":["Model-X","v2"],"limit":5}
~~~

- Use 2–64 ASCII letters and digits, with optional internal separators `.`, `_`, `/` or `-`. Case is ignored for codes. E17 excludes E170, X-E17 and E17-2. The lookup checks indexed passage text. A title alone cannot match. Each hit points to the literal identifier with `code`, `code_start` and `code_end`, independently of its surrounding excerpt.
- All supplied tags must match exactly. Use up to eight distinct tags. Attach model and firmware tags on import. The returned `version` counts publications of this document source.
- Hits are ordered by newest indexed segment first. The default limit is five, with a maximum of ten. The service examines at most 1,024 authorized full-text candidates. If `truncated` is true, narrow the filters before concluding a code is absent or all sources agree.
- `match_source` is `native` for document text or `derived` for other indexed text such as OCR and captions. Check the original when using derived evidence. `quote_start` is zero-based and `quote_end` is exclusive, in Unicode code points within the evidence segment.

Pass one to six distinct `hits[].evidence_id` values, retaining the same filters and the lookup `code`. The entire selection must still be current and readable. To compare sources without a target value, omit `expected`.

~~~json
{"evidence_ids":["EVIDENCE_ID"],"collection":"manuals","required_tags":["Model-X","v2"],"code":"E17","field":"处理办法","expected":"打开帮助页"}
~~~

| Status | Meaning / 含义 |
| --- | --- |
| `consistent` | One value across the selection and no target supplied · 选中原文给出同一值 |
| `matched` | All selected values equal the target · 符合预期 |
| `mismatch` | A single shared value differs from the target · 与预期不符 |
| `conflict` | Two or more distinct values, even within one passage · 找到多个不同值，需人工核对 |
| `insufficient` | Missing or incomplete fields, or incomplete media references · 证据不足 |
| `observed` | The configured reviewer cited the requested media · 模型给出了带引用的观察结果 |

A field check reads complete native text lines in documents and PDF text layers. It accepts `Field: value`, `字段：值` and `Field=value`. Names and values are case-sensitive. Values are trimmed, single-line and at most 160 characters. A source line can contain up to 320 characters. Up to eight distinct values per segment are cited. Conflicts take precedence over missing fields. Check `missing_ids` too.

### Keep fields with their identifier

A lookup can locate a mention in OCR, a caption, a transcript or prose. To confirm a field for a specific record, send the optional `code` in the field check. Only a complete identifier and field in the same native segment can qualify. In this example, checking for Reset with E17 gives `insufficient`. E18 gives `matched`.

~~~text
Fault code: E17
Symptom: Amber light
Fault code: E18
Remedy: Reset
~~~

- Use a standalone label such as `Code: E17`, `Error code: E17` or `SKU: SKU-209`. A standalone code or Markdown heading containing a digit, such as `E17` or `## E17`, also works. Label alphabetic codes explicitly.
- Keep the fields on consecutive lines under the identifier. A blank line, a paragraph, a section heading or a new identifier ends the association. No information is borrowed from adjacent segments, pages or subtitle cues.
- For pipe- or tab-separated rows, put one identifier and its named field in the same row, such as `| E17 | Remedy: Reset |`. For plain text, keep labels next to the value. A [native PDF table](pdf-tables.md) can also use a header row when the column geometry is unambiguous.
- The returned `code` preserves the original spelling. Both `text[code_start:code_end]` and `text[quote_start:quote_end]` refer to the selected evidence text, using zero-based Unicode code point offsets with exclusive ends.
- Omit `code` for a plain field check. If the checker sees several distinct identifiers in one segment without a requested code, it marks that segment as missing. Resolve ambiguous layouts against the original.

## Review original media · 核对媒体

For PDF, image, audio or video evidence, replace `field`, `code` and `expected` with `question`. For example, use `omnimind review EVIDENCE_ID --question "What does the display show?"`. This sends the question and selected page images, frames or audio samples to the [configured reviewer](perception.md). References are checked against all selected IDs. A valid reference establishes which samples the model cited. It cannot guarantee the observation is correct.

The MCP and LampOS tools require `OMNIMIND_AGENT_MEDIA_REVIEW=1` in addition to the reviewer configuration. The switch applies only to the tools. Direct HTTP, the desk and local CLI use the normal media configuration. Each tool call checks the caller’s grant. The service checks the selected documents and tags again after media review. A permission change applies on the next request.

媒体复核会把问题和选中的页面、图片、画面或音频样本发送给已配置的模型。模型必须引用所有选中的证据，引用齐全仍需考虑识别错误。MCP 和 LampOS 默认关闭这项调用，额外开启 `OMNIMIND_AGENT_MEDIA_REVIEW=1` 才能使用。此开关只管这两类工具。直接 HTTP 请求、工作台和本机命令行沿用[媒体复核配置](perception.md)。查编号与字段核对无需模型。
