# Link a passage to a media segment

[中文说明](#中文说明) · [HTTP API](server.md)

A curator can link a phrase in a text or PDF segment to an image, audio window or video shot. A reader can follow the link in either direction. The two ends must be **current evidence IDs in the same tenant and collection**. For a recording, choose the segment covering the intended time range.

## Try it locally

Run the following in an empty scratch directory with OmniMind installed. The example creates a short label and a blue square. It uses the default local profile. If you use a configured catalog, choose a writable collection and use the same catalog and tenant for every command.

```sh
python -c "from pathlib import Path; Path('label.txt').write_text('A📷 北厅 blue', encoding='utf8')"
python -c "from PIL import Image; Image.new('RGB', (64, 64), 'blue').save('photo.png')"
omnimind ingest label.txt photo.png -c hall
omnimind search "北厅" -c hall --modality text
omnimind search --media photo.png -c hall --modality image
```

Copy the `id` of each **search hit** into the shell variables below. Ingest returns document IDs, which identify whole revisions. Only the search hits identify individual segments.

```sh
TEXT_ID="replace-with-text-hit-id"
MEDIA_ID="replace-with-image-hit-id"
omnimind evidence "$TEXT_ID"
omnimind bind-media "$TEXT_ID" "$MEDIA_ID" --start 3 --end 5
omnimind evidence "$TEXT_ID" --related
omnimind evidence "$MEDIA_ID" --related
```

Use the exact stored segment `text`, including spaces and line breaks. The range is zero-based and excludes the end. In `A📷 北厅 blue`, the slice `[3:5]` selects `北厅`. The camera emoji occupies one Unicode code point. A combining mark counts separately. In Python, use `text[start:end]`. In JavaScript, use `Array.from(text).slice(start, end).join("")` to work in code points. Leave the text unmodified before counting. Both offsets must be integers and the selected range must be inside the segment and contain a non-whitespace character.

Repeating a binding is safe. To move the range for this pair, bind it again with the desired offsets. This example selects `blue` and then removes the link.

```sh
omnimind bind-media "$TEXT_ID" "$MEDIA_ID" --start 6 --end 10
omnimind unbind-media "$TEXT_ID" "$MEDIA_ID"
```

## REST

Start the [HTTP service](server.md) against the same catalog. These commands use its default loopback profile and the IDs above. For a service with access controls, include an authorized Bearer token on each call. Only the write operations require a write grant.

```sh
API="http://127.0.0.1:8765/api"
PAIR="$API/bindings/$TEXT_ID/$MEDIA_ID"
curl --fail -X PUT "$PAIR" -H 'Content-Type: application/json' -d '{"start":3,"end":5}'
curl --fail "$API/evidence/$TEXT_ID/related?limit=1"
curl --fail "$API/evidence/$MEDIA_ID/related?limit=1"
curl --fail -X DELETE "$PAIR"
```

`PUT /api/bindings/{text_id}/{media_id}` returns the saved range. In either direction the related hit carries the **same** binding in `scores`. An example with abbreviated IDs follows.

```json
{
  "links": ["attachment"],
  "binding": {"text_id": "abc", "media_id": "def", "start": 3, "end": 5}
}
```

The hit's top-level `start` and `end` remain media times in seconds when available. Only the offsets inside `scores.binding` index text. The binding records a curator's choice. A direct link's score of 1 expresses priority and does not measure the accuracy of a claim.

`DELETE` returns `{"removed":true}` for a removed binding and `{"removed":false}` for an already unbound, accessible pair. A read-only writer attempt returns 403. Missing or inaccessible evidence and retired IDs on PUT return 404. Invalid offsets, mismatched modalities or two accessible segments from different collections return 422.

## Python and lifecycle

Given an open `Catalog` or `KnowledgeBase`, an authorized principal `who`, and two current evidence IDs, the same operations are available directly.

```python
binding = kb.bind_media(who, text_id, media_id, start=3, end=5)
neighbors = kb.related(who, media_id, limit=10)
for hit in neighbors:
    if hit["scores"].get("binding") == binding:
        print(hit["text"][binding["start"]:binding["end"]])
removed = kb.unbind_media(who, text_id, media_id)
```

- Each pair holds one range. A passage can point to multiple media segments. Multiple text segments can point to the same media segment.
- Direct links appear before shared entities and adjacent segments, even at `limit=1`. A neighbor matching both appears once with the binding. Unlinking can leave a separately inferred neighbor.
- Each related lookup uses one database snapshot. A new revision retires the old segment and stops its direct links in both directions. Review the new evidence and bind it explicitly. Authorized writers can still remove bindings between existing historical segments.
- Deleting either document lineage removes its bindings. Updating or deleting a binding leaves the indexed text, original files, vectors and word frequencies intact. An existing catalog acquires the separate binding table when opened with this release.

## 中文说明

用一段文字或 PDF 原文中的短语关联一张图片、一段音频或一个视频镜头。两端都要使用搜索结果里的片段 `id`，并且属于同一租户、同一集合的当前版本。录音或视频请按时间选中具体片段。

先按上面的示例查看 `omnimind evidence "$TEXT_ID"` 返回的完整 `text`。偏移量从零开始，按 Unicode 码点计数，含起点、不含终点。例如 `A📷 北厅 blue` 的 `[3:5]` 选中“北厅”。表情 📷 占一个码点。使用 JavaScript 时可用 `Array.from(text)` 计算位置。选区必须在片段内且包含非空白字符。

- 绑定或调整选区使用 `omnimind bind-media "$TEXT_ID" "$MEDIA_ID" --start 3 --end 5`，对应 `PUT /api/bindings/{text_id}/{media_id}`，请求体为 `{"start":3,"end":5}`。同一对片段只保留一处选区，重复提交相同范围只保留一条记录。
- 从任意一端运行 `omnimind evidence "$MEDIA_ID" --related`，或调用 `GET /api/evidence/{evidence_id}/related`。直接关联排在普通邻居之前。返回的 `scores.binding` 始终按文字、媒体的顺序标注两个 ID。其内部的 `start` 和 `end` 是文字偏移，音视频结果顶层的同名字段表示秒数。
- 解除关联使用 `omnimind unbind-media "$TEXT_ID" "$MEDIA_ID"` 或 `DELETE /api/bindings/{text_id}/{media_id}`。两个片段仍可访问时，首次删除返回 `{"removed":true}`，再次删除返回 `{"removed":false}`。
- 写入和解绑都需要写权限。任一端更新版本后，旧关联不再参与双向查找，请核对新版本后重新绑定。删除任一端所属的文档会清理关联。原文、词频和向量不会因绑定操作而改变。
