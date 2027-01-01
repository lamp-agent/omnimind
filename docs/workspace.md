# 工作台 · Workspace

[English](#workspace) · [本机启动](local.md) · [共享知识库](shared-library.md) · [接口](server.md)

在本机运行 `omnimind serve` 后，打开[工作台](http://127.0.0.1:8765/)。使用其他端口时按启动窗口显示的地址打开。选择左侧的知识库，再在检索框下选择快捷方式，或用检索策略菜单切换模式。

## 新建知识库与更新文件

新建时输入一个没有在用的名称。首份资料入库之前，如果另一位使用者已在同名库里上传了文件，工作台会停下并保留待传文件。换一个名称再试。要追加资料，请用「上传文件」。

同名文件上传到原知识库会更新这一来源。原有的自定义标题会保留。标签留空时，每个文件分别沿用自己的标签。输入标签会替换整批文件的标签，选择「清空已有标签」可移除它们。新资料默认使用文件名且没有标签。同一批里有重名文件时会显示提示，当前检索只显示最后成功上传的那份。发布期间若有其他人修改同一来源，请核对最新版后再试。需要保留两份同名资料供同时检索时，请使用不同的知识库或单独指定 [API 来源](server.md)。

## 打开保存的引用

对话里的每个来源都显示引用时的版本号。比如第一轮引用 v1，资料更新后新一轮引用 v2，点击各自的引用可以分别回到当时的原文。

在片段或文件详情里点「复制引用」。下次在侧栏点「打开引用」或按 **Alt+O**，粘贴整条引用，按 **Enter** 打开。手机上先展开左上角菜单。也可以直接粘贴 Agent 返回的 32 位证据 ID 或文件 ID。按 **Esc** 关闭。

如果对方也能访问同一服务，在详情里点「复制链接」。对方打开链接后用自己的账号连接，就能查看原版本。链接只包含服务地址和编号，不附带令牌、原文、聊天记录或高亮。对方也能在「打开引用」中粘贴同一服务的链接。地址是 `127.0.0.1` 或 `localhost` 时，链接指向使用者自己的电脑。跨设备请先配置双方都能访问的[共享服务](shared-library.md)。

工作台按编号读取你有权查看的原版本，不受左侧当前知识库筛选的限制。证据 ID 打开原片段，文件 ID 打开整份文件的详情。资料更新或撤下后，保留的原版本会标出「历史版本」。粘贴文字里的标题、页码和时间只供参考。音视频回到片段起点，逐字位置可用[逐字定位](moment-quotes.md)核对。没有访问权限或原版本已删除时，无法打开引用。

## 怎样查证一条工单

1. 给手册添加型号和固件标签，例如 `Model-X` 和 `v2`。在同一条目里用独立行记录 `故障码: E17` 和 `处理办法: 打开帮助页`。
2. 选择「工单核对」，输入“Model-X v2 出现 E17，该怎么处理？”。也可以在标签框填 `Model-X, v2`，在下方指定编号、字段名和预期值。字段名应与原件一致，默认查「处理办法」。
3. 结果会标明匹配的编号、适用标签和来源。出现冲突时分别打开引文核对。型号不清、缺少对应字段或结果不完整时，先根据提示补充条件。
4. 需要自行选择来源时，改用「查编号」。输入完整编号，按标签筛选后，勾选 1 至 6 个片段核对字段。结论仅覆盖所选片段。[编号和字段对应规则](evidence-review.md) · [示例工单](tickets.md)

工单引文里的「修订入库时间」表示该版本加入知识库的时间，生效日期请查原件。遇到 PDF 表格，橙框标出当前引文，绿框同时标出关联的表头或单元格，便于核对编号与字段值是否同行。如果原文明确列出了对应的型号或固件，打开引文也能看到这些位置。

「查编号」「工单核对」「制度核对」和「逐字定位」使用已有索引。单独选择「查看原始音画或页面」并提交问题时，会把问题和所选样本发送给配置的[媒体复核模型](perception.md)。

## 按业务日期核对制度

选择「制度核对」，展开「制度原文示例」可以复制一份示例。将下面五行保存为 `.txt` 文件并上传。建议一份短文件只放一条记录，确保编号、适用范围和字段保留在同一个片段里。

```text
制度编号: TR-7
适用部门: 研发部
生效日期: 2026-10-01
有效期至: 2026-10-31
住宿上限: 500 元
```

分别填入 `TR-7`、`研发部`、`2026-10-08` 和 `住宿上限`。部门和字段名须与原文一致。「业务日期」是事件发生当天，引用中的「修订入库时间」记录文件何时加入知识库。

- 「有效期至」包含当天，示例在 10 月 31 日仍适用。改成「失效日期」后，10 月 31 日当天已失效。无截止日期时写 `有效期至: 长期有效`。
- 核对范围是当前有权读取的资料。仅一条记录适用时显示字段值。多条记录同时适用时，即使金额相同，也需要逐条查看引文。无法确认适用记录时，可打开另列的编号匹配资料自行核查。

## 在原件上找位置

- **PDF 和图片**　打开带引文的片段，可用上方箭头切换高亮。工作台会在预览中标出当前引文。点击「放大」看清表格或小字。OCR 位置按整行标记。遇到位置不明确的引文，直接对照上方原文和原件。[位置标记说明](regions.md)
- **音视频和字幕**　选择「逐字定位」，输入记得的 2 至 160 字原话。可以只搜转写，或只搜字幕。点击音视频结果从命中起点播放。独立字幕文件可直接查看原文。结果会注明词、整句或字幕条目的时间范围。跨片段记录只显示当前片段覆盖的部分。[时间精度与覆盖范围](moment-quotes.md)

默认按原文匹配，保留标点。字形不确定时，选择「简繁通查」，输入 4 至 160 个连续汉字。查“核对绿色标签”可以定位到“核對綠色標籤”。结果保留原文，字形有变化时标出「简繁匹配」。核对整句和上下文后再引用。含数字、空格或标点的短语请选择「原文匹配」。

搜索小写英文短语时，可以选择「英文逗号」。例如输入 `check the inlet` 也能找到 `check, the inlet`。结果会保留原话并标注逗号停顿。此选项只查单行，语音中的额外匹配需要逐词时间。查多行字幕时请选择「原文匹配」。

## 删除前确认版本

删除框会列出当前版本号、集合与来源。确认后，这一来源的所有历史版本和引用都会一并失效。如果同事已上传新版，工作台会保留新旧资料、刷新文件列表并提示重新核对。需要暂时下架文件夹中的资料时，请使用[同步撤下](folder-sync.md)，仍能从原引用回查。

## 按版本核实

进入「文件管理」，可以同时筛选类型、多个标签和关键词。文件必须包含全部选中的标签。精确标签区分大小写，关键词可匹配标题、来源和标签中的一部分。

打开保留了多个版本的文件，展开「对照修订记录」。选择另一份修订，查看文件、标签和片段数变化。输入序号或用箭头切换片段。高亮从第一处到最后一处文字差异，内部可能包含相同文字。重新分段会改变同一序号的内容，核对时可打开各自的原件。手册修订号和产品固件版本分别显示。

## Workspace

Chat citations show the revision number alongside the title. If a source changes between turns, open each citation to compare the original passages.

Before deleting a source, check the current revision and collection in the confirmation dialog. Deletion removes the full revision history. If another editor publishes a new revision in the meantime, the workspace keeps both revisions and refreshes the list. Review the new one before trying again. To remove synced material from current results while preserving citations, use [folder retirement](folder-sync.md).

Start `omnimind serve` and open the [local workspace](http://127.0.0.1:8765/), or use the address printed at startup. Choose a collection, then select a shortcut below the search box or use the search method menu.

### Create a collection and update files

Choose an unused name for a new collection. If someone else adds a document there first, the desk stops and keeps the queue. Enter a different name to retry. Use **Upload** to add to an existing collection.

Uploading the same filename to the same collection updates that source. The desk keeps custom titles. Leave tags blank to keep each file's own tags, enter replacements for the entire batch or select **Clear existing tags** to remove them. A new file defaults to its filename and no tags. The desk flags duplicate filenames in a batch. Only the last successful upload for a source appears in current results. If another person changes the source during indexing, review the latest version before retrying. For two searchable files with the same name, use different collections or supply different [sources via HTTP](server.md).

### Open a saved citation

Select **Copy citation** on a passage or file. Choose **Open citation** in the sidebar or press **Alt+O**, paste the whole line and press **Enter**. On mobile, open the menu at the top left first. A 32-character evidence ID opens the passage. A file ID opens the file details. Press **Esc** to close.

Choose **Copy link** in the details panel to send someone a direct link. It contains the service address and ID. It carries no token, excerpt, highlighting or conversation. The recipient needs their own access to the same service. They can open the link in a browser or paste it into **Open citation** on that service. A loopback URL points to the recipient's computer. To share across devices use a [shared address](shared-library.md) both readers can reach.

The workspace uses the ID to fetch the cited revision from any collection you can read, regardless of the sidebar filter. The title, page and times in the pasted text are for reference. For audio or video, the player opens the segment. Use [Find quote](moment-quotes.md) for a more precise time. Superseded or withdrawn material appears as a **Historical revision** while retained. Deleted revisions and material outside your current access are unavailable.

### Check a ticket

Tag both manuals with `Model-X` and `v2`. Keep `Code: E17` and `Remedy: Open Help` on separate lines in the same entry.

- Choose **Check ticket** and ask “How do I fix E17 on Model-X v2?” Open the extra options and enter `Remedy` as the field. The default field is `处理办法`. An expected value is optional.
- If entries disagree, open the citations to compare them. If the model, firmware or field is unclear, supply the missing information. If there are too many matches, narrow the search by tag or collection.
- To pick your own sources, choose **Code lookup**. Enter the complete identifier and any required tags. Select one to six passages, then check a field. The result covers just that selection. [Code and field rules](evidence-review.md)

**Revision added** shows when that revision entered the library. Check the original for its effective date. In PDF tables, follow the highlights from the header to the code and value in the same row. The viewer also marks the exact model and firmware passages when available.

These searches use indexed text. Selecting **Review original media or pages** and submitting a question sends it and the selected samples to the [configured media reviewer](perception.md).

### Check a policy by event date

Select **Policy check** and expand **Example policy record (.txt)**. Save the example as a short `.txt` file and upload it. Keep each record in one segment, ideally one per file. Enter `TR-7`, `Engineering`, `2026-10-08` and `Lodging limit`. Copy the department and field names exactly. The event date determines which rule applies. **Revision added** shows when the file entered the library.

**Effective through** includes the final day and accepts `open-ended`. **Expires on** excludes that day. The check uses the current files you can access. It shows a value only for a single applicable record. If several apply, open each citation even when their values agree. If the check is inconclusive, review any sources listed under the matching policy ID.

### Trace a citation

For a PDF or image, open a cited passage. The arrows beside the quote move between highlights. The preview follows the selected highlight. For a table with verified positions, an orange outline follows the active cell and green outlines show related cells. Use **Zoom** to inspect small print. OCR highlights an entire line. If a location is ambiguous or missing, compare the quoted text with the source. [Preview locations](regions.md)

For timed text, select **Find quote** and enter a phrase of 2–160 characters. Choose transcripts, subtitles or both. Open a result to play from the matched time or read a standalone subtitle. Timings may cover a word span, a full utterance or a subtitle cue. A clipped match covers only the selected segment. [Timing details](moment-quotes.md)

**Literal** preserves punctuation. For 4–160 consecutive Chinese characters, **Simplified & traditional** can find the other script. A match for `核对绿色标签` may show `核對綠色標籤`. Read the original text and the full sentence before quoting. Use **Literal** when the phrase includes punctuation, spaces or digits.

For lowercase English phrases, select **English commas** to find `check, the inlet` when searching for `check the inlet`. Results keep the original words and flag the comma. This option stays on one line and needs word timings for extra speech matches. Choose **Literal** for multiline subtitles.

### Compare revisions

In **Files**, combine type, exact tags and free text. Tags must all match and are case-sensitive. Free text searches across titles, source names and tags.

Open a document with previous versions and expand **Compare revisions**. Select a revision and step through segments by position. The panel shows changes to metadata and text. Highlighting spans the first through last difference, which can include unchanged text. Segments may shift after edits. Check the original files when their boundaries differ. A document revision is separate from a firmware tag.
