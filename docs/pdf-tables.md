# 按编号核对 PDF 表格 · Check a PDF table by code

[English](#check-a-pdf-table-by-code) · [查编号与核对原件](evidence-review.md) · [预览定位](regions.md) · [评测结果](../benchmarks/results/pdf-tables.json)

## 处理办法在哪一行

一页手册有三个相似的故障码，处理办法只在表头标了一次。复制 PDF 文字时，三个编号可能连在一起，随后才是三个值。核对时需要同时看编号所在的行和字段所在的列。

| 故障码 | 处理办法 | 级别 |
| --- | --- | --- |
| E17 | 复位 | 低 |
| E170 | 重启 | 高 |
| E17-2 | 检查线缆 | 低 |

导入时保留机型和固件标签。用 `POST /api/lookup` 查到 E17 后，将返回的 `evidence_id` 填入 `POST /api/review`。核对时保留相同的筛选条件。

~~~json
{"evidence_ids":["EVIDENCE_ID"],"collection":"manuals","required_tags":["Model-X","v2"],"code":"E17","field":"处理办法","expected":"复位"}
~~~

也可以直接向 `POST /api/ticket` 提交工单。省略 `expected` 时，所有选中原件给出相同值才会得到 `consistent`。

~~~json
{"question":"Model-X v2 的 E17 怎么处理？","collection":"manuals","required_tags":["Model-X","v2"],"code":"E17","field":"处理办法"}
~~~

两条路径都先检查原文中明确写出的键值对。传入编号且逐行检查未找到匹配时，才会对候选 PDF 读取表格。上例中 E17 对应“复位”。把编号改成 E17-2 便能核对“检查线缆”。若一份原件缺少所需字段，查看 `missing_ids`。若出现不同答案，查看 `conflict` 的各条引文。

## 同一个故障码适用于哪些设备

同一本手册可能同时带有 `Perch`、`Kestrel`、`v3` 和 `v4` 四个标签。只看这些标签，无法判断 XR9 的处理办法。下面三行分别给出不同操作。

| 型号 | 固件版本 | 故障码 | 处理办法 |
| --- | --- | --- | --- |
| Perch | v3 | XR9 | 复位 |
| Kestrel | v4 | XR9 | 等待 |
| Perch | v4 | XR9 | 关闭 |

发送 `required_tags: ["Perch","v4"]` 和 `code: "XR9"` 时，只有第三行适用。请求 Kestrel v3 时没有适用行，不能借用其他型号或固件的处理办法。若标签同时包括 v3 和 v4，表格却没有明确的版本列，也无法确认处理办法。

表头可用“型号”“产品型号”“机型”“固件”“固件版本”“版本”或对应的英文标签。表中每个适用条件都要与文档标签和本次选择相符。如果同页列出了多个已标记的型号，请在筛选条件中明确选择其中一个。相同编号和适用条件出现两行时，即使值相同也需要人工确认。每格只填一个型号或版本。

## 怎样复核

表格引文含三个可独立核对的原文位置。每个位置均属于该引文的 `evidence_id`、`version` 和 `page`。

| 内容 | 原文 | 片段内起止位置 | 预览坐标 |
| --- | --- | --- | --- |
| 编号 | `code` | `code_start`, `code_end` | `table.code_quad` |
| 字段名 | `table.header.quote` | `table.header.quote_start`, `table.header.quote_end` | `table.header.quad` |
| 单元格值 | `quote`，与 `value` 相同 | `quote_start`, `quote_end` | `table.value_quad` |

若表中有型号或固件列，引文还会包含相应的 `scope.model` 或 `scope.version`。各项的 `value` 和 `quote` 都是该行单元格的原文。`quote_start`、`quote_end`、`quad` 定位单元格，`header` 保存对应列名的原文、位置和坐标。

起止位置从证据片段开头按 Unicode 码点从零计数，不含结束位置。坐标从同一片段的[预览图](regions.md)左上角算起，四个顶点顺时针排列，横纵坐标均在 0 到 1 之间。值和表头可以在原文字串里相距很远。

## 适用范围

- 当前可读的 PDF 有原生文字层，整页文字在同一片段里，能与原件和预览图核对。原件不超过 16 MiB，单页文字层最多 4,096 个字符，片段内原生文字最多 1,800 个码点。
- 页面只有一张规则表格，含表头共 2 至 32 行、2 至 8 列，最多 128 个单元格。每格独占一行中的一个文字块，最长 160 个码点。列之间须有清楚的空隙，每列沿左边、右边或中心对齐。
- 只允许一个明确的编号列，如“故障码”“编号”“料号”、`Code`、`Error code`、`ID` 或 `SKU`。编号须完整匹配，忽略英文字母大小写。同一编号的各次出现都须位于编号列，核对适用条件后只能命中一行。字段名须与表头完全相同，包含大小写。
- 合并或换行单元格、空格子、占位符、重复表头、适用范围不明的重复编号、页眉页脚干扰、倾斜或旋转文字、跨页和跨片段的表格都可能导致证据不足。此时请打开原件检查。图片、扫描件的 OCR 和自动描述可以帮助查找资料，无法单独凭它们确认表格值。

## Check a PDF table by code

Use [lookup and review](evidence-review.md) with both a code and the exact field name, or send a ticket. For example, a page with **Code**, **Remedy** and **Priority** can identify the Remedy for E17 even if the PDF stores all codes before all remedies. An explicit field on a text line takes precedence. The table check only opens candidate PDFs after the identifier and field pass a native-text filter. It runs locally without a model call.

Use a single, unrotated table with one distinct header row and one recognized identifier column such as Code, Error code, ID or SKU. Codes are case-insensitive. Every occurrence of the target code must belong to the identifier column. Exactly one row must apply. Field names are case-sensitive. Keep cells on one line, leave space between columns and align every column on its left edge, right edge or center. The accepted grid has 2–32 rows including the header, 2–8 columns, up to 128 cells and up to 160 characters per cell.

**Shared manuals.** Use a Model or Product column for the device, and a Firmware, Firmware version or Version column for the release. Each cell must have one value. An explicit scope must agree with the document tags and the requested filters. When the table lists several tagged models, select one of them. A document tagged for multiple firmware versions needs a printed version column and a selected version. In the XR9 table above, `["Perch","v4"]` selects the last row. There is no answer for `["Kestrel","v3"]`. Two rows for the same code, model and version remain ambiguous even if their values agree.

The authorized, current PDF must fit within 16 MiB. The complete visible page text must fit in a single native passage of at most 1,800 Unicode code points, with at most 4,096 characters in the PDF text layer. The reader verifies the source digest, rendered preview and text. Missing or duplicate headers, unresolved duplicate codes, merged cells, empty cells, wrapped lines, extra blocks and page rotations can prevent a result. Inspect the original if the evidence is insufficient. OCR and captions alone cannot establish a table value.

A table citation retains three literal spans in the same evidence segment. `code_start` and `code_end` locate the identifier. `quote_start` and `quote_end` locate the value. `table.header` contains the column name as `quote`, its `quote_start` and `quote_end`, and a `quad`. Count Unicode code points from zero and exclude the end. Draw the header, `table.code_quad` and `table.value_quad` on [the cited preview](regions.md) using four clockwise corners normalized from the top left.

When the selected row has explicit applicability columns, the citation also includes `scope.model` or `scope.version`, or both. Each provides the cell's `value`, `quote`, `quote_start`, `quote_end` and `quad`, together with the column's `header` quote, offsets and quad.

## 复现评测 · Reproduce the comparison

Install the development dependencies and run the [benchmark](../benchmarks/pdf_tables.py) in a checkout with a PDF renderer that can display Chinese glyphs.

~~~sh
python -m benchmarks.pdf_tables --output work/pdf-tables.json
~~~

| [固定样本结果 · Results](../benchmarks/results/pdf-tables.json) | 答对 / Correct | 漏答 / Missed | 负例误答 / False answers |
| --- | ---: | ---: | ---: |
| 逐行键值对 · Literal fields on text lines | 0/48 | 48 | 0/48 |
| 按空白分列 · Rectangular whitespace rows | 6/48 | 42 | 0/48 |
| 带版面核对 · Review with page geometry | 48/48 | 0 | 0/48 |

评测在临时库里导入 64 个合成 PDF，使用已知证据 ID 核对字段。16 页正例覆盖中英文、按行或按列写入、四种列序，每页分别查 E17、E170、E17-2。48 个负例覆盖缺失或重复表头、相似编号、重复编号、空值、行错位、换行、旋转、第二张表、编号仅见于其他列和两个编号列。48 个正确结果均通过编号、表头、值的原文偏移和坐标检查。这组数据衡量的是已知页面上的规则表格核对能力。多型号和多版本的例子另见[适用范围用例](../tests/test_pdf_tables.py)，不计入上表。

The [protocol](../benchmarks/pdf_tables.py) pins the fixture manifest before ingestion. It compares the original line reader, a reader that splits rectangular rows on whitespace, and the complete field check on each known passage. Sixteen generated pages cover two languages, two writing orders and four column arrangements. Each has three near-matching codes. A further 48 pages test 12 ambiguous or unsupported cases in each language and writing order. The citation check requires all three exact text slices and measures the left and bottom edges of their boxes against independently specified drawing anchors, allowing six PDF points per axis. `positive_review_ms` measures the local review call for positive queries only. Ingestion, page retrieval and HTTP transport are outside the timing. These figures describe the generated layouts and the recorded software versions.

### Portable Chinese fixtures · 中文样例的字体

For consistent rendering on machines without Chinese fonts, run `python -m benchmarks.pdf_tables --embedded-cjk --output work/pdf-embedded.json`. This variant embeds a [small licensed font subset](../benchmarks/fixtures/cjk/README.md) and records separate hashes for the font and the test panel. [Linux](../benchmarks/results/pdf-tables-linux.json) and [Windows](../benchmarks/results/pdf-tables-windows.json) each reproduced 48/48 fields with all three anchors and rejected all 48 negative cases. The application never substitutes this sample font into your files.

同一批表格用 `--embedded-cjk` 嵌入样例字形后，在 Linux 和 Windows 上均答对并定位 48 道题，48 道负例均未误答。处理自己的 PDF 时，如果文字可以复制，预览却缺字，请优先让导出程序嵌入字体，或为运行环境安装合适的中文字体后重新入库。缺少可见字形时，系统可能返回证据不足。
