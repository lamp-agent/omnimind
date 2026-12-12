# Optional approximate vector search

OmniMind normally computes exact similarities. Large, stable libraries can opt
into [USearch](https://github.com/unum-cloud/usearch) HNSW for the dense
candidate stage. The final scores still come from the encoder's similarity
function and the original float32 vectors in SQLite. Sparse search is unchanged.

## Enable and warm

Install from the checkout with `python -m pip install -e ".[ann]"` and select
the same data directory and encoder used during ingestion. After bulk ingestion,
issue a warm-up query for each common grant and filter. For example, in PowerShell:

```powershell
$env:OMNIMIND_ANN = 'usearch'
omnimind search "projector" --collection manuals --mode dense
```

In Bash set `export OMNIMIND_ANN=usearch` before the same search. To return to
exact search set `OMNIMIND_ANN=exact` in the process environment. The CLI,
HTTP service and MCP server each inherit their own settings.

| Setting | Default and effect |
| --- | --- |
| `OMNIMIND_ANN` | `exact`. Only `usearch` enables approximate candidates. |
| `OMNIMIND_CACHE_MB` | 64 MiB for the existing exact vector cache. Set to 0 to stream exact vectors. |
| `OMNIMIND_ANN_MIN_ROWS` | By default the larger of 4,096 and the first row count exceeding the exact cache budget, estimating 4 bytes per dimension plus an 8-byte row id. Set to 0 to force a build for a small test. |
| `OMNIMIND_ANN_EXPANSION` | Automatic per-shard search breadth from 1,024 through 4,096, increasing with row count and dimensionality. An explicit integer is clamped between the candidate count and 8,192. |

A cached exact matrix is often faster at small scales. Use exact search for
historical reads, frequently updated libraries, small filtered collections or
workloads requiring completeness. Approximate retrieval can lose neighbors,
particularly when the final similarity differs from cosine. Evaluate it using
your own queries and embeddings before deployment.

## Snapshot lifecycle

1. A search begins inside the same SQLite read transaction as the final lookup.
   The graph contains only current rows matching that tenant, collection grant
   and modality filter. A query by evidence ID reuses this graph and excludes
   the query itself. Time-travel queries always scan exactly.
2. The cache lives under `OMNIMIND_HOME/ann-v1`. The scope digest includes
   catalog identity, encoder, dimensions, USearch version, threshold, SQL
   filter and its parameters. The directory name also includes the catalog
   epoch. A new document version or deletion advances that epoch globally.
3. On a miss, one process builds a complete snapshot under a filesystem lock.
   Other requests for unbuilt scopes continue with exact search while it builds.
   The first request pays the build cost synchronously. Avoid this on a live
   request path by warming after an ingestion batch.
4. The builder streams batches of 512 vectors into one graph at a time.
   Shards target roughly 96 MiB of float16 vectors and graph data, with
   1,024–65,536 rows per shard. This is a sizing estimate. Construction also
   needs native workspace, SQLite buffers and a serialized shard. The cache
   publishes by renaming a completed directory on the same local filesystem.
5. Searches memory-map one shard at a time. The process checks SHA-256 before
   opening each new file identity and caches just the checksums. The closest
   match across query windows wins for each candidate. The union is trimmed
   to twice the dense pool, at most 800 ids. SQL applies the original grant
   again and the engine reranks the survivors using full-precision vectors.
6. Cache misses prune old generations and retain up to eight recent scope
   snapshots per epoch. Cleanup is best effort when another process holds an
   open file. Corrupt snapshots trigger a rebuild. Unavailable cache storage
   falls back to exact search.

Treat snapshot files as sensitive derivatives of the original material.
Access checks do not erase files. Stale files can remain until the next cache
cleanup. For physical removal of cached derivatives, stop all index clients
and clear only the generated `ann-v1` directory. Keep the SQLite catalog and
originals. Use a trusted local filesystem with working locks and atomic directory
renames. Checksums detect accidental damage. They do not authenticate untrusted
snapshots.

## Reproduce the microbenchmark

With `.[ann,dev]` installed, run these commands from the project root:

```bash
python -m pytest -q tests/test_ann.py
python tests/test_ann.py 25000 128 50
python tests/test_ann.py 70000 256 50
```

The three numbers are authorized row count, vector dimensions and number of
queries. The benchmark generates independent normalized Gaussian vectors and
queries with fixed seeds. Two extra near-duplicates are outside the allowed
scope. Both paths use the real SQL filter and dense reranker with a 60-result
pool. The test forces approximate candidates even for small collections.
Times cover the dense stage and SQLite transaction. They exclude media decoding,
embedding, sparse search, answer generation and network I/O. Recall is the
mean fraction of the exact top ten present in the approximate top ten.

One Windows x64 run on an Intel Core i9-13900KF with USearch 2.26.6 produced:

| Rows × dimensions | Search | p50 | p95 | Top-10 recall |
| --- | --- | ---: | ---: | ---: |
| 25,000 × 128 | Exact, streaming | 99.33 ms | 126.61 ms | 100% |
| 25,000 × 128 | Exact, cached | 5.36 ms | 9.74 ms | 100% |
| 25,000 × 128 | USearch warm | 21.96 ms | 26.18 ms | 99.8% |
| 70,000 × 256 | Exact, streaming | 735.23 ms | 834.36 ms | 100% |
| 70,000 × 256 | USearch warm | 156.39 ms | 206.44 ms | 97.8% |

The 25,000-row graph took 12.16 s for the first query, including construction,
and occupied 10,119,860 bytes. This run informed the small-collection cutoff.
An earlier breadth of 128 recovered only 65.0% of exact neighbors on this
workload. The default now uses at least 1,024.

The 70,000-row test exceeded the 64 MiB exact cache budget. The two USearch
shards used 46,240,028 bytes and the cold query took 104.63 s. In a prior run
with a fixed breadth of 1,024, recall was 82.0% and median latency was 98.18 ms.
Widening the larger shard's breadth to 4,096 traded additional query time for
better recall. The test rebuilds each graph. Parallel insertion and other
workloads on this development machine can affect the measurements.

These synthetic results measure approximate nearest-neighbor behavior on this
host. They do not establish semantic retrieval quality, a million-row throughput
guarantee or a ranking against other knowledge systems.

## 中文说明

默认使用精确检索。对于大批量入库后读取频繁的资料库，可安装 `.[ann]` 并设置
`OMNIMIND_ANN=usearch`。建议每次批量入库结束后按常用权限范围和筛选条件预热。
首次查询需要构建索引，更新和删除资料都会使当前世代失效。内存可容纳的小型集合
继续走精确搜索，历史时间查询也使用精确搜索。

近似检索仅负责产生候选，随后仍按原始访问范围筛选，再用原始向量重排。快照保存在
`ann-v1` 下，包含资料的派生向量，需要按原资料同等保护。表中的召回率表示与
精确向量排序前十名的重合程度。上线前需使用真实问题检查答案和证据命中率。
