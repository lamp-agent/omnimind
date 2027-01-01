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

## Optional batching for concurrent text queries

Batching is **off by default**. It may help when multiple clients send different short questions to the same GPU at once. It adds a wait on a single cache miss. Set these variables before creating the library or running `omnimind serve` with your usual model and access settings. The Windows launcher clears inherited batch settings.

| Environment variable | Range | Default |
| --- | --- | --- |
| `OMNIMIND_QUERY_BATCH_MS` | 0 to disable, 1–8 ms to collect requests | 0 |
| `OMNIMIND_QUERY_BATCH_SIZE` | 2–8 distinct questions | 4 |

Only the four built-in neural profiles above can batch, with the cache enabled. Each group shares the same library, encoder, tenant, subject, permissions and requested collection. Questions longer than 512 UTF-8 bytes run separately. Cache hits skip the wait. Identical misses share a row even during inference.

The first caller collects questions without holding the model lock or starting a worker thread. Collection ends when full or at the deadline. Scheduling, time waiting for the model and inference can add further latency. Each library tracks up to 16 distinct pending questions. Additional misses run individually. The group releases its question text after encoding. If inference fails, the callers receive the error and can retry.

E5 uses the last attended token after left padding. Gemma averages the unmasked states and can split the group into smaller batches. Different input lengths and BF16 rounding can change the order of close matches. Before enabling batching, compare two fresh runs on the same index, GPU, precision and authorization scope.

1. Keep the cache at 4 MiB and batch size at 4. Set the window to 0 ms for one run and 6 ms for the other. Warm up with a separate question.
2. Release four clients together for each group of new questions. Mix short and longer prompts, repeat the same workload in both runs and record how many rows the encoder actually processed per call. Measure repeated questions separately.
3. Compare each question's vector cosine similarity, top result and top five evidence IDs. Check throughput, median and p95 request latency, including single-client latency. Leave batching off if ranking changes matter or the added wait outweighs the benefit.

## 文本查询缓存

多个客户端通过[同一个服务](shared-library.md)反复查询同一个问题时，可以复用主模型算出的文本向量。每次请求都会重新检查权限、读取当前索引并排序。文档新增、修订或删除生效后，下一次搜索就能看到变化。

缓存容量和有效期在启动时读取，任一项设为 `0` 即关闭缓存。内置 Gemma、Gemma + Signal、E5 和 E5 + Gemma 默认每个知识库实例使用 4 MiB 向量预算，其他编码器默认关闭。有效期默认 300 秒，命中不续期。Windows 启动时可用 `-QueryCacheMB 4 -QueryCacheTTL 120` 把有效期改为两分钟。

- 同一实例、编码器、租户、调用者、集合授权、写权限和指定集合下，去掉首尾空白后完全相同的问题可以复用向量。并发的相同请求也能共用一次编码。
- 适用于常规向量检索、混合检索和 PDF 页面检索。带媒体、证据引用、历史时间、追问上下文或附件的请求会绕过该缓存。关键词搜索、音频专家和重排各自独立运行。
- 缓存只在内存中保存带密钥的摘要、到期时间和向量，不保存问题原文、媒体、引用或结果。向量也可能包含敏感信息。每个实例最多保留 4096 条记录，元数据另占少量内存。容量不足时优先淘汰最久未用的条目。到期后不会再复用，访问该条目或淘汰时清理，重启清空。
- 请将本地模型文件保持只读。文件丢失、替换或大小、修改时间发生变化时，启用缓存的检索会报错。恢复原模型后重启服务。如果更换向量空间，请新建索引。仅在自定义编码器能为相同输入稳定生成相同向量时手动开启缓存。

测速时将容量分别设为 0 和 4 MiB，各启动一次服务。先用另一个问题预热，再以同一身份查询目标问题。分别记录首次耗时和重复请求的中位数、P95，同时核对两组结果的证据 ID 和分数。按固定顺序回放预先录制的向量时，请保持缓存关闭。

### 并发短问题合批

**默认关闭**。多个客户端同时向同一块 GPU 提交不同的短问题时，可以尝试合批。单个问题未命中缓存时也会多等一会儿。请在创建知识库实例或用原有模型和权限配置运行 `omnimind serve` 前设置环境变量。Windows 启动脚本会清除继承的合批参数。

- `OMNIMIND_QUERY_BATCH_MS` 默认 0，设为 1–8 指定收集问题的毫秒数。改回 0 并重启即可关闭合批，查询缓存仍可独立使用。
- `OMNIMIND_QUERY_BATCH_SIZE` 默认 4，允许 2–8 个不同问题。

只有启用查询缓存的上述四种内置神经模型配置参与合批。知识库实例、编码器、租户、调用者、权限和指定集合必须全部一致。超过 512 个 UTF-8 字节的问题单独编码。命中缓存时无需等待，编码期间到达的相同问题也能共用一次推理。

首个请求负责收集问题，收满或到时就提交给模型。等待期间不占模型锁，也不启动后台线程。线程调度、等待模型和推理本身还要另计耗时。每个实例最多跟踪 16 个等待或正在编码的不同问题，超出的新问题单独编码。合批完成后释放问题原文。推理失败时，同组调用者都会收到错误，可以重试。

E5 左侧补齐输入后取最后一个有效词元，Gemma 对有效位置求均值，还可能拆成更小的批次。输入长度和 BF16 舍入可能改变相近结果的排序。建议固定索引、GPU、精度和授权范围，分别重启服务做对照。

1. 缓存固定为 4 MiB，每批上限 4 个问题。两轮收集时间分别设为 0 和 6 毫秒，先用另一个问题预热。
2. 每组让四个客户端同时发出长短不同的新问题。两轮使用同一组问题，记录编码器每次实际处理的行数。重复问题另行计时。
3. 逐题核对向量余弦相似度、首条结果和前五条证据 ID，再比较吞吐量、请求延迟中位数和 P95，并单测一个客户端的延迟。若排序变化影响使用，或多等的时间抵消了并发收益，请保持关闭。

## Windows launch options

Use `-QueryBatchMS 6 -QueryBatchSize 4` to opt into groups of up to four short questions in a six-millisecond window. The launcher requires a built-in neural profile and a nonzero query cache and TTL. These flags are separate from the [vector block budgets](vector-cache.md). Compare the [measured rankings and latency](encoder-latency.md) for the intended model before deployment.

Windows 启动器用 `-QueryBatchMS 6 -QueryBatchSize 4` 启用短问题合批。默认关闭。需要本地神经模型和非零的查询缓存容量与有效期。合批可能影响数值和排序，建议在自己的资料上比较后再选用。

## Reusing candidate scores

For repeated questions on a large library, try `OMNIMIND_CANDIDATE_CACHE_ENTRIES=32` or `-CandidateCacheEntries 32` on Windows. The default is 0 (off), the maximum is 1,024. Entries share `OMNIMIND_QUERY_CACHE_TTL` (300 seconds by default, 0 disables reuse). This setting works independently of the embedding memory budget, including with the built-in local encoder.

For a current text search using exact retrieval, the service can reuse the first lists of lexical and dense scores. Each entry holds a keyed digest, a deadline and up to 400 pairs per list (12,800 bytes of numeric data plus bookkeeping). The key includes the catalog ID and publication counter read inside the search transaction, subject and permissions, search options and exact vector bytes. Changing the library, including from a second process, invalidates reuse for subsequent read transactions. A concurrent search already in progress can still see its original snapshot. Matching cold requests can share a scan. A busy service with many distinct questions may see extra waiting and little benefit.

The service re-reads permitted rows and ranks the evidence on every request. No query text, document text or response is stored in this cache. File and history searches, evidence lookups, PDF page grouping, additional pages, approximate search, audio expert scoring and custom encoders bypass it. Use a fresh process after restoring a backup. Across [2,906 immediately repeated questions](public-support.md#immediately-repeated-searches--重复提问), local hybrid search P95 fell from 366.09 to 55.58 ms. Each pair had a guaranteed hit. Measure your own hit rate before sizing the cache.

### 重复检索的候选分数

同一个问题经常重复出现时，可以设置 `OMNIMIND_CANDIDATE_CACHE_ENTRIES=32`，Windows 启动器用 `-CandidateCacheEntries 32`。默认关闭，最多 1,024 条。有效期与 `OMNIMIND_QUERY_CACHE_TTL` 共用，默认 300 秒，设为 0 即关闭。它与查询向量缓存的容量相互独立，内置本地编码器也能用。

在当前版本上用文字做精确检索时，服务可复用第一批关键词和向量候选。每条记录有摘要、过期时间和两组编号与分数，数值部分最多 12,800 字节。库标识、发布序号、访问者、权限、检索条件和向量内容都要一致才能复用。其他进程更新资料后，新查询会读取新的发布序号。已经开始的查询仍按原快照完成。相同请求同时到达时可以共用一次扫描。如果每次都问不同的问题，等待开销可能超过收益。

每次检索都会重新按权限取回原文并排序。该缓存不保存问题原文、文档内容或最终答复。文件查询、历史版本、证据回查、PDF 按页分组、后续补查、近似检索、音频专家打分和自定义编码器都跳过该缓存。还原备份后，请重新启动服务。

[2,906 道真实问题的复测](public-support.md#immediately-repeated-searches--重复提问)中，同一问题立即重问时，本地混合检索 P95 从 366.09 降到 55.58 毫秒。每道题都先查一次，确保命中。选择缓存容量时，请另行测量自己业务的重复率。
