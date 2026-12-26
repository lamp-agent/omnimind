# 查编号与核对原件 · Lookup and review

[English](#lookup-and-review) · [离线演示](support-demo.md) · [工作台与 Agent 共用资料](shared-library.md) · [合成工单评测](support-benchmark.md)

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
omnimind review EVIDENCE_ID -c manuals --tag Model-X --tag v2 --field 处理办法 --expected 打开帮助页
~~~

将 `EVIDENCE_ID` 换为上一步返回的 `evidence_id`。一次可传入 1 至 6 个不同 ID。两次都带齐标签。标签区分大小写，文件必须满足全部标签。产品固件 v2 与系统记录的文档修订号 `version` 相互独立。重新发布同一来源后，仍有权限的人可回看保留的旧引用。整组选项中只要有一条已过期、无权读取或标签不符，核对就会失败，需要重新查询。

编号可出现在原文或识别、描述文字里。检查 `match_source`。遇到 `derived` 请回看原件。字段核对只读取原文独立行，按字面比较，不会把 OCR、转写或模型描述当作字段。若一个片段混有多款产品或多条故障码，核对结果只能说明字段在片段中出现过。应打开原文确认对应关系，或按产品拆分资料后再查。

## Lookup and review

| Action | HTTP | MCP | LampOS |
| --- | --- | --- | --- |
| Locate a code | `POST /api/lookup` | `kb_lookup` | `omnimind_lookup` |
| Check selected evidence | `POST /api/review` | `kb_review` | `omnimind_review` |

Send this lookup body. The same arguments work over the two tool interfaces. Supply identity through the configured client grant.

~~~json
{"code":"E17","collection":"manuals","required_tags":["Model-X","v2"],"limit":5}
~~~

- Use 2–64 ASCII letters and digits, with optional internal separators `.`, `_`, `/` or `-`. Case is ignored for codes. E17 excludes E170, X-E17 and E17-2. The lookup checks indexed passage text. A title alone cannot match.
- All supplied tags must match exactly. Use up to eight distinct tags. Attach model and firmware tags on import. The returned `version` counts publications of this document source.
- Hits are ordered by newest indexed segment first. The default limit is five, with a maximum of ten. The service examines at most 1,024 authorized full-text candidates. If `truncated` is true, narrow the filters before concluding a code is absent or all sources agree.
- `match_source` is `native` for document text or `derived` for other indexed text such as OCR and captions. Check the original when using derived evidence. `quote_start` is zero-based and `quote_end` is exclusive, in Unicode code points within the evidence segment.

Pass one to six distinct `hits[].evidence_id` values, retaining the same filters. The entire selection must still be current and readable. To compare sources without a target value, omit `expected`.

~~~json
{"evidence_ids":["EVIDENCE_ID"],"collection":"manuals","required_tags":["Model-X","v2"],"field":"处理办法","expected":"打开帮助页"}
~~~

| Status | Meaning / 含义 |
| --- | --- |
| `consistent` | One value across the selection and no target supplied · 选中原文给出同一值 |
| `matched` | All selected values equal the target · 符合预期 |
| `mismatch` | A single shared value differs from the target · 与预期不符 |
| `conflict` | Two or more distinct values, even within one passage · 找到多个不同值，需人工核对 |
| `insufficient` | Missing or incomplete fields, or incomplete media references · 证据不足 |
| `observed` | The configured reviewer cited the requested media · 模型给出了带引用的观察结果 |

A field check reads complete native text lines in documents and PDF text layers. It accepts `Field: value`, `字段：值` and `Field=value`. Names and values are case-sensitive. Values are trimmed, single-line and at most 160 characters. A source line can contain up to 320 characters. Up to eight distinct values per segment are cited. Conflicts take precedence over missing fields. Check `missing_ids` too. If the passage contains several products or codes, verify which one the field belongs to in the original.

## Review original media · 核对媒体

For PDF, image, audio or video evidence, replace `field` and `expected` with `question`. For example, use `omnimind review EVIDENCE_ID --question "What does the display show?"`. This sends the question and selected page images, frames or audio samples to the [configured reviewer](perception.md). References are checked against all selected IDs. A valid reference establishes which samples the model cited. It cannot guarantee the observation is correct.

The MCP and LampOS tools require `OMNIMIND_AGENT_MEDIA_REVIEW=1` in addition to the reviewer configuration. The switch applies only to the tools. Direct HTTP, the desk and local CLI use the normal media configuration. Each tool call checks the caller’s grant. The service checks the selected documents and tags again after media review. A permission change applies on the next request.

媒体复核会把问题和选中的页面、图片、画面或音频样本发送给已配置的模型。模型必须引用所有选中的证据，引用齐全仍需考虑识别错误。MCP 和 LampOS 默认关闭这项调用，额外开启 `OMNIMIND_AGENT_MEDIA_REVIEW=1` 才能使用。此开关只管这两类工具。直接 HTTP 请求、工作台和本机命令行沿用[媒体复核配置](perception.md)。查编号与字段核对无需模型。
