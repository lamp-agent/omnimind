# Search PDF pages

[中文说明](#中文说明) · [HTTP API](server.md) · [Development measurements](vidore-fusion.md)

Use **PDF pages** in the workspace when you need the printed page behind a claim. The page number is the one-based position in the PDF. A page label printed in the document may differ.

~~~sh
omnimind ingest report.pdf -c reports
omnimind search-pages "rental expenses" -c reports -n 5
omnimind page-index -c reports
omnimind search-pages "rental expenses" -c reports -n 5
omnimind verify -c reports
~~~

The first search works immediately. The optional `page-index` command encodes the preview and the text of each page separately. It requires a write grant. Use the same catalog, encoder, model paths and enrichment configuration as the service. For deployed instances, run the command in the service environment. A configured remote encoder can receive page text and previews. Use it only for sources approved for that service. The built-in lightweight encoder needs no model downloads. Use a semantic encoder such as [local EmbeddingGemma 2](gemma.md) for visual meaning.

## Reading the result

Send a text query to `POST /api/search/pages` with optional `collection` and `limit` (1–100, default 5). For example, send `{"query":"rental expenses","collection":"reports","limit":5}`. The response is an array of ordinary evidence hits. Python clients can call `kb.search_pages(who, "rental expenses", collection="reports")`.

- Each `(document_id, page)` occurs at most once. Only current PDF revisions in the caller's scope participate. The evidence `id` and its text, page, source and preview belong to the same immutable passage.
- `scores.page_ranks` lists one-based positions in three independent rankings. They are passage search, whole-page BM25 and the optional mean of image and text similarities. A missing position is `null`. Each list contributes up to 100 distinct pages.
- `scores.page_count` and `scores.page_views_indexed` count authorized pages and pages with an extra vector record for the active encoder. The third ranking participates only when those counts agree. To index just one collection, limit the query and the index command to that collection.
- If passage search found the page, the hit gives the highest-ranked passage. Otherwise the result opens its first passage and `scores.page_passage_score` is `null`. Read the complete page before quoting an answer. A page reference is not an answer or a bounding box.
- `scores.page_direct` is the sum of rank contributions. `scores.page_support` is a small bonus for pages in a document with high-ranking matches. The final `score` combines them. These values are specific to this search mode. See the [exact formula](vidore-fusion.md#ranking-rule).

A page with no text has no BM25 matches. The optional visual ranking assigns zero to its missing text similarity. Clear scans may benefit from [OCR](enrich.md). OCR, source text and captions can all be wrong.

## Lifecycle and cost

Overlapping source chunks are joined using native Unicode offsets. When available, native text is used once. A scanned page can use its OCR text. Page retrieval reads the catalog in one snapshot. A small, permission-scoped vocabulary can be reused until the catalog changes. For large scopes it scans page text and keeps postings for query terms. Each fully indexed search also scans the authorized page vectors in batches. This can be expensive on very large collections.

The extra vectors use about `4 × embedding dimensions × (pages + pages with text)` bytes before SQLite overhead. They are linked to the first passage of each page. Each completed page is committed separately. Re-running the command resumes unfinished work. Ingestion of another PDF or a new revision can make coverage partial again. Older page vectors remain linked to their archived revisions until the source is deleted. Scope updates take effect on the next request. Use `omnimind verify` to check the extra vectors, including authorized historical revisions.

## 中文说明

在工作台选择“PDF 页面”，输入关键词或一句话。每页只保留一个可打开的片段。页码从 PDF 文件的第一页开始数，可能与纸面印刷页码不同。页面检索只查当前有权访问的 PDF。

初次检索会把段落和整页词频两路结果合在一起。要单独比较原图和正文，在与服务一致的环境中运行 `omnimind page-index -c reports`。把 `reports` 换成实际集合。这个命令需要写权限，支持中断后再运行。若启用了远程编码器，先核对它是否可以接收本库的文字与预览图。

新入库或修订后，图文向量可能暂时只覆盖部分页面。系统会继续使用前两路，等本次查询范围全部补齐后启用第三路。限定集合可以避免其他尚未完成的集合影响当前查询。结果中显示每一路的排名。未在段落检索中命中、只靠整页检索找到的页面会打开本页第一段，引用答案前请查看原页。

MCP 和 LampOS 的原搜索工具均可传 `{"query":"租金支出","group_by":"page","limit":5}`。支持按集合过滤。想追查明确绑定的录音或视频，请另用[文档与附件](bindings.md#中文说明)。
