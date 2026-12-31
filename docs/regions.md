# Locate a citation in a preview

[中文说明](#在预览中定位引文) · [Page search](pages.md) · [Code and field checks](evidence-review.md) · [OCR](enrich.md) · [HTTP API](server.md)

A printed table can contain the same value in several rows. To open the correct cell, keep the exact passage ID **and** the two character offsets from the citation. A page number alone cannot disambiguate the rows.

## Locate an exact slice

Send a JSON body to `POST /api/evidence/{evidence_id}/regions` using the same grant as for the preview. For a passage containing exactly `Pump E17\nMotor E17`, the following selection points to the value in the second row.

~~~json
{"quote":"E17","quote_start":15,"quote_end":18}
~~~

Use the text of the evidence segment. Count Unicode code points from zero and exclude the end. In JavaScript, use `Array.from(text).slice(start, end).join('')`. The quote must contain visible text and be at most 512 code points. Omit both offsets only if the exact quote occurs once. Case, punctuation, spaces and newlines matter. A quote at the wrong offset never moves to a similar string elsewhere.

The result identifies the same `evidence_id`, `document_id`, `version`, `page` and `is_current` as the authorized segment. Keep these fields with the overlay. A retained, readable historical citation opens its own revision with `is_current: false`. The endpoint never substitutes a newer page.

| Status | What to display |
| --- | --- |
| `located` | Draw each `regions[].quad` over `GET /api/evidence/{evidence_id}/preview`. |
| `ambiguous` | Multiple text matches or more than one OCR box for the same line. Use offsets for repeated native text or inspect the full preview. |
| `unavailable` | No verified location. Show the unmarked preview or the passage text. |

Both non-located results contain an empty `regions` array. The endpoint does not return a partial highlight if it cannot place part of the citation. A malformed request, such as a single offset or a span of the wrong length, fails validation. An unavailable evidence ID and a forbidden one return the same missing-resource response.

Each region contains `source`, `quote`, `quote_start`, `quote_end` and `quad`. The offsets refer to the **segment**, including when a quote splits across lines or columns. Line breaks and spaces between boxes need no highlight. Each quad contains four clockwise `[x, y]` corners in normalized coordinates from the top left. Multiply by the displayed image width and height and account for any margins around the image. Use the stored preview, especially for rotated pages and photographs with orientation metadata.

- **`native`** covers PDF glyphs. OmniMind reopens the PDF and compares its rendered preview and text with the indexed revision. It accounts for crop boxes, rotation and overlap between long text segments. A page with more than 100,000 characters, a changed rendering or uncertain character alignment can leave the citation unmarked.
- **`ocr`** uses the stored recognition quadrilateral for the **entire detected line**, even for a substring. The returned quote still covers only the selected characters. OCR can misread the original. Repeated OCR lines may have been deduplicated in the searchable text, so an offset alone cannot always choose a box.

Images and scanned PDFs need [OCR during ingestion](enrich.md). A generated caption has no source coordinates. For a mixed PDF, request a native quote and an appended OCR line separately. A selection can produce up to 128 boxes. These operations are local and require no new index or model call.

## Reproduce the placement test

Install the development dependencies in a checkout. The first command uses native PDF text. Add the OCR extra to include PNG screenshots and image-only PDFs in the second command.

~~~sh
python -m benchmarks.regions
python -m benchmarks.regions --ocr --output work/regions.json
~~~

The [measurement](../benchmarks/results/regions.json) covers generated material. The [protocol](../benchmarks/regions.py) fixes English and Chinese labels, the three target cells per page, both column orders, four native page rotations and the pixel and overlap thresholds. The runner checks its fixture manifest before creating a temporary catalog. Only aggregates and runtime versions enter the report.

The native cases contain repeated values. The printed row label determines the offset to pass to the locator. For the optional OCR cases the query uses the known target string. The reference box is the extent of visible dark pixels in the independently specified cell, using grayscale below 128. No PDF glyph positions or OCR detections enter that calculation. The metric compares this box with the smallest axis-aligned rectangle containing the returned corners. Intersection over union (IoU) is the shared area divided by the combined area.

`iou50_hits` counts targets at IoU ≥ 0.50. `misplaced` counts returned locations below that threshold. `missing_text` and `no_location` distinguish a missing text match from a match without usable coordinates. Both contribute zero to `mean_iou`. `whole_preview_mean_iou` describes how much of the original full preview the target occupies. `false_locations` counts boxes drawn on negative controls, including absent words, stale offsets and unanchored repeated native values. This is a placement check on a known passage. It does not measure page ranking or answer correctness.

### Measured placement on generated pages

| Input | IoU ≥ 0.5 | Mean IoU | Incorrect boxes on controls |
| --- | ---: | ---: | ---: |
| Native PDF | 48/48 | 0.98448 | 0/48 |
| Scanned PDF with OCR | 12/12 | 0.85702 | 0/8 |
| Screenshot with OCR | 12/12 | 0.85702 | 0/8 |

[Run details](../benchmarks/results/regions.json) include the generator fingerprint and OCR version. The scan and screenshot tests reuse the same layouts. Measure actual document layouts before depending on precise highlighting.

## 在预览中定位引文

一张表里可能有两处 E17。使用引文的证据 ID、原句和起止位置，请求 `POST /api/evidence/{evidence_id}/regions`，就能在对应版本的预览图上标出具体位置。页码是 PDF 中的顺序页号。旧引用仍在授权范围内时，返回原修订版和 `is_current: false`。

上面的示例用 `Pump E17\nMotor E17` 作为片段原文。位置从零开始按 Unicode 码点计算，左闭右开，换行也占一个位置。引文最长 512 个码点。只有原文中唯一出现的引文才可同时省略两个位置。若指定的位置与原文不符，系统不会改选别处的相同文字。

- `located` 表示可定位。每个框的 `quote_start`、`quote_end` 都相对于整个片段，跨行和跨列的引文可能分成多个框。四个点按顺时针排列，左上角为原点，坐标范围为 0 到 1。请按同一证据的预览图实际显示尺寸换算。
- `ambiguous` 表示文字或 OCR 行有多个位置。原生文本可补充偏移。若搜索文本合并了重复的 OCR 行，请直接查看原件。
- `unavailable` 表示没有可确认的位置。预览发生变化、文字层无法对齐或引用来自生成描述时，页面保留原样。

PDF 原生文字按字形定位。图片和扫描件须在入库时启用 OCR。OCR 框覆盖检测到的整行，引文只返回用户选中的文字。混合页请分别选择原生文字和追加的 OCR 行。定位时无需重新建库，也不会调用模型。

[查看合成材料的定位结果](../benchmarks/results/regions.json)。原生 PDF 共 16 页、48 个目标单元格，另有 48 次反例检查。可选的 OCR 测试使用 4 张截图和 4 页扫描件，各含 12 个目标。每个框都与预先指定单元格内的可见像素范围比较。交并比达到 0.50 计为命中，识别缺字和未能定位都以零分计入平均值。这个测试只评估已找到片段后的定位效果。
