# Offline multilingual text reranking

A cross-encoder reads a **query and a passage together**. It can distinguish a passage answering “How long does the trip take?” from one saying only that train travel is convenient. OmniMind optionally applies this second pass to text queries in hybrid mode. It runs on CPU and does not require reindexing.

The default installation makes no model downloads. Set up the local files below on the machine running OmniMind. Unset `OMNIMIND_RERANK_MODEL` and restart the process to turn the second pass off.

## Install a pinned model

The tested model is [cross-encoder/mmarco-mMiniLMv2-L12-H384-v1](https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1/tree/1427fd652930e4ba29e8149678df786c240d8825). Its model card specifies Apache-2.0 and lists 14 languages, including Chinese and English. This example uses the publisher's quantized AVX2 graph for x86 CPUs. The ONNX graph and tokenizer total about 136 MB. Model weights are separate from the code.

```sh
python -m pip install -e '.[rerank]'
```

Run this script once from the repository root. It verifies the SHA-256 hashes against the pinned artifacts and refuses to replace an existing model directory.

```python
import hashlib
from pathlib import Path
from urllib.request import urlopen

folder = Path("models/rerank")
folder.mkdir(parents=True, exist_ok=False)
base = (
    "https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1/"
    "resolve/1427fd652930e4ba29e8149678df786c240d8825/"
)
for source, name, expected in [
    ("tokenizer.json", "tokenizer.json",
     "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626"),
    ("onnx/model_quint8_avx2.onnx", "model.onnx",
     "6c2513767fb63d008a4377bef7a7a3555433d9436342bb53e35a3a72ffc52d4b"),
]:
    partial = folder / (name + ".part")
    digest = hashlib.sha256()
    with urlopen(base + source, timeout=120) as stream, partial.open("xb") as out:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != expected:
        raise RuntimeError(f"Unexpected digest for {name}")
    partial.rename(folder / name)
```

Set the directory in the environment **before** starting a service or invoking the CLI.

```sh
export OMNIMIND_RERANK_MODEL="$PWD/models/rerank"
export OMNIMIND_RERANK_THREADS=2
```

In PowerShell:

```powershell
$env:OMNIMIND_RERANK_MODEL = (Resolve-Path models/rerank).Path
$env:OMNIMIND_RERANK_THREADS = "2"
```

Run `python -m pytest -q tests/test_rerank.py` with the development extras installed. With a configured model, four tests compare pairs of passages for questions in Chinese or English, one runs the full retrieval path and one checks both truncation budgets. These small checks detect broken tokenization, polarity and model execution. They do not estimate accuracy on a real collection.

## Choose a reranking budget

The default after enabling the model is `OMNIMIND_RERANK_BUDGET=full`. Set this variable on the server before startup. Restart after changing it. The setting has no effect without a configured reranker.

| Budget | Candidate positions | Maximum tokens per query and passage pair |
| --- | ---: | ---: |
| `full` | 24 | 384 |
| `compact` | 12 | 192 |

Each window counts all positions, including items with no text. The pair limit includes the model's special tokens. The tokenizer truncates the longer side first. With `compact`, evidence beyond position 12 cannot move into the first 12 and the scorer may miss important words near the end of a passage. Compare both latency and ranking on the same questions before choosing.

On [2,906 TeX questions](public-support.md#reranking-2906-questions--全量重排), compact reranking raised first-place hits from 578 to 658. P95 for the complete search rose from 314 to 1,855 ms on one ONNX thread. A [separate full-budget run](public-support.md#full-reranking-budget--常规重排) raised first-place hits from 578 to 664 and P95 from 639 to 5,841 ms. Reranking is off by default.

## Ranking semantics

1. The first stage applies the caller's permissions, query filters and hybrid retrieval. Only positions inside the selected window can change.
2. The second stage scores entries with nonempty text, including OCR, captions and transcripts. It leaves evidence without text in place with its original score. Media and evidence-ID queries bypass this step, as do lexical-only and dense-only runs.
3. Each pair is encoded with the model's own tokenizer, up to the selected pair limit. Source strings are capped at 1,024 query characters, 160 title characters and 4,096 evidence characters before tokenization. Batches of at most four are grouped by length to reduce padding.
4. The sorting signal is `0.35 × prior + 0.65 × sigmoid(logit / 2.5)`. These weights are a heuristic. The original retrieval score, raw model logit and fused value appear in `scores.prior`, `scores.cross_encoder` and `scores.fused`. The returned `score` is constrained by adjacent fixed media and tail positions to keep the list descending. Ties can result. None of these values represent a probability of correctness.

Each process lazily creates one CPU session and serializes reranking calls. The default is two inference threads, configurable from one to four. Restart after replacing model files. A configured model error surfaces to the caller. The engine never downloads other weights as a fallback.

Measure effectiveness with and without the option on the **same** corpus, questions and first-stage configuration. See [evaluation](evaluation.md) for the retrieval harness. The second pass adds computation and cannot recover an item absent from the candidate window. Text truncation may also miss relevant material near the end of a long passage.

## Reproduce a paired retrieval experiment

Point `DATA` at a local SciFact directory in BEIR format and `MODEL` at the verified model directory. Use a new benchmark index and the same Python environment for both commands. Keep trace files local.

```sh
export OMNIMIND_ENCODER=local
unset OMNIMIND_RERANK_MODEL
python -m benchmarks --suite beir --data "$DATA" --k 10 --trace \
  --index-dir work/scifact --modes hybrid --output work/base.json
export OMNIMIND_RERANK_MODEL="$MODEL"
export OMNIMIND_RERANK_THREADS=4
python -m benchmarks --suite beir --data "$DATA" --k 10 --trace \
  --index-dir work/scifact --modes hybrid --output work/reranked.json
python -m benchmarks.compare work/reranked.json work/base.json
```

The harness requests 50 evidence hits, removes repeated documents and scores the first ten documents. Text reranking runs before the final evidence cutoff. A positive paired change on SciFact supports a claim about this text collection only. It cannot establish visual, audio or video retrieval quality.

### Observed SciFact test split

This paired run used 5,183 documents, 11,221 indexed segments and 300 scored queries. Both systems used the same local-v2 index. The comparison used Windows, Python 3.12.10, ONNX Runtime 1.32.0, tokenizers 0.23.3 and four inference threads. Timings reflect a shared development machine and include retrieval. Treat them as a cost signal, not a deployment target.

| Configuration | Hit@1 | Recall@10 | MRR@10 | nDCG@10 | Median | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Hybrid | 0.563333 | 0.810667 | 0.644622 | 0.679253 | 92 ms | 132 ms |
| [Hybrid + quantized mMiniLMv2](../benchmarks/results/scifact-reranked.json) | 0.606667 | 0.827111 | 0.682769 | 0.712150 | 1,927 ms | 4,885 ms |

The [paired bootstrap](../benchmarks/results/scifact-reranked-vs-hybrid.json) used 1,000 resamples and seed 42. The nDCG@10 difference was +0.0329 (95% interval +0.0134 to +0.0534). Recall@10 changed by +0.0164 (−0.0050 to +0.0394), an interval that includes zero. Against the [BM25 reference](../benchmarks/results/scifact-reranked-vs-bm25.json), the nDCG@10 difference was +0.0724. Better ordering here came at a substantial latency cost. Reranking remains opt-in.

## 中文说明

可选的本地交叉编码器把问题和候选段落放在一起评分。完成上面的模型下载与校验后，指定 `OMNIMIND_RERANK_MODEL` 并重新启动服务即可，无需重新入库。默认关闭。CPU 推理默认使用两个线程。

此功能仅用于文字查询的混合检索。默认对前 24 个位置中的文字、转录、OCR 或描述重新打分，每组问题和候选合计最多 384 个词元。服务启动前设 `OMNIMIND_RERANK_BUDGET=compact`，范围缩到前 12 个位置，每组最多 192 个词元。较短的输入可能截掉段尾的重要信息，排在第 12 名之后的候选也无法通过这轮重排进入前列。纯媒体保留原始位置和分数。用附件或证据 ID 查询时跳过文字重排。建议在同一套真实问题上同时对比排序质量与响应时间，再决定是否启用。

## Repeating a text search

A long-running service can reuse **only the raw reranker scores**. Set `OMNIMIND_RERANK_CACHE_ENTRIES=256` before opening the library. The default is 0 (off), the maximum is 4,096 entries per library. `OMNIMIND_QUERY_CACHE_TTL` sets the lifetime in seconds, from 0 to 86,400, default 300. Zero disables reuse. The [embedding cache](query-cache.md) has a separate memory budget. You can use score reuse with the lightweight encoder.

The service checks permissions, retrieves candidates and fuses the scores on every request. Reuse requires the same library, model instance, principal and grants, collection, modality filter, grouping, trimmed question and entire ordered scoring window. A changed title or passage in the input, another evidence ID, a revised document or even a different neighbor can require a fresh pass. This preserves the original batching of the quantized model. Concurrent identical requests can share one evaluation. Historical, follow-up, PDF page and attachment searches bypass reuse.

Each entry contains a keyed digest, an absolute expiry and up to 24 numeric scores. The cache retains no question, passage, hits or permissions. Treat the scores as sensitive. Expired entries leave on access or eviction, hits never extend their lifetime, and the least recently used entry goes first. Restart the service after changing models or settings.

To measure this on the [eight office cues](encoder-latency.md), run `python -m benchmarks.rerank_latency --model "$OMNIMIND_RERANK_MODEL" --output work/rerank-latency.json`. The probe verifies the pinned files above, warms two readers on the same index and checks complete results, including scores and source IDs. It alternates the readers on 32 repeats, synchronizes four clients on a new question, then checks a second revision. Use [a separate retrieval evaluation](public-support.md) to judge relevance.

在 [2,906 道 TeX 社区问题](public-support.md#reranking-2906-questions--全量重排)中，轻量重排的首位命中从 578 增至 658，前十命中从 1,055 增至 1,069。单线程 ONNX 的检索 P95 从 314 毫秒增至 1,855 毫秒。另一次[常规重排实验](public-support.md#full-reranking-budget--常规重排)中，首位命中从 578 增至 664，前十命中从 1,055 增至 1,120，P95 从 639 毫秒增至 5,841 毫秒。启用前，请在实际资料库里对照首条命中、前十命中和延迟。

## 重复提问

运行服务前设置 `OMNIMIND_RERANK_CACHE_ENTRIES=256`，允许每个库在进程内保留 256 组重排分数。默认关闭，最多 4,096 组。有效期与向量缓存共用 `OMNIMIND_QUERY_CACHE_TTL`，默认 300 秒，设为 0 关闭复用。向量缓存的容量单独配置。轻量编码器也可以使用重排缓存。

每次检索照常检查权限、读取目录并融合当前分数。只有调用身份、授权、筛选范围、分组方式、问题、模型实例和整组待打分内容与顺序一致，才会复用打分。这样可以保留量化模型原来的分批方式。不同文档版本会重新打分，历史查询、追问、PDF 页面检索和附件扩展跳过复用。缓存中只留带密钥的摘要、到期时间和至多 24 个数值。替换模型或变更配置后请重启服务。

## Measured score reuse · 重排缓存实测

The [0.24.1 probe](https://github.com/lamp-agent/omnimind/tree/e3ade69cf88f3127b7879348727be02b71b8371b) used a Core i9-13900KF, one ONNX thread, the quantized model above, local-v2 and the same eight short cues. Each process compared two readers sharing one warmed session and catalog. Both disabled the embedding cache. Score reuse was off for one reader and set to 256 entries for the other. Values below are milliseconds from the start of search to return of all eight hits.

| System | Repeated question, median | Repeated question, P95 | Four simultaneous requests, slowest |
| --- | ---: | ---: | ---: |
| [Windows, Python 3.12.10](../benchmarks/results/latency/rerank-win.json) | 242.0 → 5.4 | 300.7 → 9.7 | 1,232.5 → 274.8 |
| [Ubuntu under WSL, Python 3.12.3](../benchmarks/results/latency/rerank-wsl.json) | 248.0 → 12.2 | 529.2 → 317.3 | 2,229.0 → 537.9 |

Across 32 repeats, calls to the cross-encoder fell from 32 to 0. For four simultaneous requests on an unseen question, calls fell from four to one. Both readers scored the new document revision once. All paired responses matched, down to the IDs and score breakdowns. Other jobs shared the host. The high WSL tail latency is a reason to measure under production load. First-time questions still pay for inference.

两轮分别在 Windows 和 WSL 下运行。32 次重复提问节省了 32 次打分，4 人同时提同一个新问题只算一次。两个读者在换版后都重新打分，所有返回字段一致。测试只含八段短字幕，机器上同时有其他任务。WSL 缓存命中时仍有较慢的请求。长文档、新问题和跨账号访问应分开测。
