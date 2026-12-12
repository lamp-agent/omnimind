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

Run `python -m pytest -q tests/test_rerank.py` with the development extras installed. With a configured model, four tests compare pairs of passages for questions in Chinese or English, and a fifth runs the full retrieval path. These small checks detect broken tokenization, polarity and model execution. They do not estimate accuracy on a real collection.

## Ranking semantics

1. The first stage applies the caller's permissions, query filters and hybrid retrieval. Only the first 24 candidate positions can change.
2. The second stage scores entries with nonempty text, including OCR, captions and transcripts. It leaves evidence without text in place with its original score. Media and evidence-ID queries bypass this step, as do lexical-only and dense-only runs.
3. Each pair is encoded with the model's own tokenizer, using up to 384 tokens after truncation. Source strings are capped at 1,024 query characters, 160 title characters and 4,096 evidence characters before tokenization. Batches of at most four are grouped by length to reduce padding.
4. The sorting signal is `0.35 × prior + 0.65 × sigmoid(logit / 2.5)`. These weights are a heuristic. The original retrieval score, raw model logit and fused value appear in `scores.prior`, `scores.cross_encoder` and `scores.fused`. The returned `score` is constrained by adjacent fixed media and tail positions to keep the list descending. Ties can result. None of these values represent a probability of correctness.

Each process lazily creates one CPU session and serializes reranking calls. The default is two inference threads, configurable from one to four. Restart after replacing model files. A configured model error surfaces to the caller. The engine never downloads other weights as a fallback.

Measure effectiveness with and without the option on the **same** corpus, questions and first-stage configuration. See [evaluation](evaluation.md) for the retrieval harness. The second pass adds computation and cannot recover an item absent from the candidate window. Text truncation may also miss relevant material near the end of a long passage.

## 中文说明

可选的本地交叉编码器把问题和候选段落放在一起评分。完成上面的模型下载与校验后，指定 `OMNIMIND_RERANK_MODEL` 并重新启动服务即可，无需重新入库。默认关闭。CPU 推理默认使用两个线程。

此功能仅用于文字查询的混合检索。前 24 个位置中，有正文、转录、OCR 或描述的候选可以重新排序。纯媒体保留原始位置和分数。用附件或证据 ID 查询时跳过文字重排。建议在同一套真实问题上同时对比排序质量与响应时间，再决定是否启用。
