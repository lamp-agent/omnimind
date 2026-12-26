# Text query cache

[中文说明](#文本查询缓存) · [Shared library](shared-library.md) · [Encoders](embeddings.md)

When several clients repeat the same question through one long-running service, OmniMind can reuse the primary text embedding. Each request still checks access, reads the current catalog and ranks the evidence. A new document, a revised page or a deletion takes effect on the next search after publication.

Set these integer values before starting the service. Either zero disables the cache.

| Environment variable | Windows launcher | Range | Default |
| --- | --- | --- | --- |
| `OMNIMIND_QUERY_CACHE_MB` | `-QueryCacheMB` | 0–256 MiB | 4 for built-in `gemma`, `gemma+signal`, `e5`, `e5+gemma`. Otherwise 0 |
| `OMNIMIND_QUERY_CACHE_TTL` | `-QueryCacheTTL` | 0–86400 seconds | 300 |

- A hit requires the same library instance, encoder, tenant, subject, collection grants, write permission, requested collection and question after trimming surrounding whitespace. Case and internal spacing matter. Concurrent identical requests can share one model run.
- Standard dense and hybrid searches and PDF page search can share the vector. Media inputs, evidence references, historical queries, follow-ups and attachment searches bypass this cache. Lexical search, audio experts and rerankers do their own work.
- Entries hold a keyed digest, an expiry time and vector bytes in memory. The cache keeps no question text, media, citations or results. Treat vectors as sensitive. Every library instance has its own vector byte budget plus metadata for up to 4,096 entries. Least recently used entries go first. Hits never extend the lifetime. Expired entries are discarded on lookup or eviction. Restarting clears the cache.
- Keep native model files read-only. If file identity, size or modification time changes or a file disappears, cached searches fail. Restore the snapshot and restart. When switching embedding spaces, create a new index. Only opt in a custom encoder if it returns stable vectors for identical input.

To measure the effect, compare two service starts with budgets of 0 and 4 MiB. Warm up each with a different question, then time the first request and repeated requests separately under one grant. Check that IDs and scores match. Report median and p95 latency for repeats alongside first-request latency. Leave caching off for benchmarks that replay recorded vectors in a fixed order.

## 文本查询缓存

多个客户端通过[同一个服务](shared-library.md)反复查询同一个问题时，可以复用主模型算出的文本向量。每次请求都会重新检查权限、读取当前索引并排序。文档新增、修订或删除生效后，下一次搜索就能看到变化。

上表参数在启动时读取，任一项设为 `0` 即关闭。内置 Gemma、Gemma + Signal、E5 和 E5 + Gemma 默认每个知识库实例使用 4 MiB 向量预算，其他编码器默认关闭。有效期默认 300 秒，命中不续期。Windows 启动时可用 `-QueryCacheMB 4 -QueryCacheTTL 120` 把有效期改为两分钟。

- 同一实例、编码器、租户、调用者、集合授权、写权限和指定集合下，去掉首尾空白后完全相同的问题可以复用向量。并发的相同请求也能共用一次编码。
- 适用于常规向量检索、混合检索和 PDF 页面检索。带媒体、证据引用、历史时间、追问上下文或附件的请求会绕过该缓存。关键词搜索、音频专家和重排各自独立运行。
- 缓存只在内存中保存带密钥的摘要、到期时间和向量，不保存问题原文、媒体、引用或结果。向量也可能包含敏感信息。每个实例最多保留 4096 条记录，元数据另占少量内存。容量不足时优先淘汰最久未用的条目。到期后不会再复用，访问该条目或淘汰时清理，重启清空。
- 请将本地模型文件保持只读。文件丢失、替换或大小、修改时间发生变化时，启用缓存的检索会报错。恢复原模型后重启服务。如果更换向量空间，请新建索引。仅在自定义编码器能为相同输入稳定生成相同向量时手动开启缓存。

测速时将容量分别设为 0 和 4 MiB，各启动一次服务。先用另一个问题预热，再以同一身份查询目标问题。分别记录首次耗时和重复请求的中位数、P95，同时核对两组结果的证据 ID 和分数。按固定顺序回放预先录制的向量时，请保持缓存关闭。
