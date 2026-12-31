# Measuring model latency

[中文](#模型时延测试) · [Vector scaling](scale.md) · [Query cache](query-cache.md) · [E5](e5.md)

Run the [probe](../benchmarks/encoder_latency.py) from the repository with the project installed. The default is an offline CPU smoke test. Each run needs a new report path and a fresh process. The optional neural profiles require local model directories and the corresponding package extras.

~~~sh
python -m benchmarks.encoder_latency --cache-mb 0 --output work/off.json
python -m benchmarks.encoder_latency --cache-mb 4 --output work/on.json
python -m benchmarks.encoder_latency --compare work/off.json work/on.json
python -m benchmarks.encoder_latency --encoder gemma --device cuda --gemma models/embeddinggemma-2 --output work/gemma.json
python -m benchmarks.encoder_latency --encoder e5+gemma --device cuda --gemma models/embeddinggemma-2 --e5 models/e5-omni-7B --decoder-mb 14000 --output work/dual.json
~~~

Choose `--resident N` for an explicit count from 0 to 28, or a positive `--decoder-mb` for a device-aware limit. E5 always uses the streamed decoder here. Record the actual `resident_layers`. For short concurrent questions repeat a neural run with `--batch-ms 6`. To isolate vector-only ranking set `--mode dense` in both runs.

## Reading a report

An eight-cue bilingual office example enters a new SQLite library through the normal ingestion API. All queries use a separate read-only principal. Opening includes encoder construction and weight verification. Indexing includes the first forward pass. Python and the optional PyTorch import occur before the opening timer. The operating system may already have cached weight files. The timings start at synchronous search and end when the ordered hits return, excluding HTTP and client rendering.

| Trial | Workload |
| --- | --- |
| first | One search after ingestion, before warming the retrieval cache |
| new | 24 distinct short questions, one at a time |
| repeat | First question from the previous phase, 32 times by default |
| same | Four workers starting together with an unseen identical question |
| parallel | The original 24 questions in six groups of four, with a fresh query cache |

Reports include median and nearest-rank P95, wall time, process CPU time, process peak RSS and, for CUDA, PyTorch peak allocated and reserved memory. The GPU counters cover this process's PyTorch allocator. Each phase records the number of primary encoder calls and rows. A dual call still runs both models. The concurrent phase compares the actual float32 vectors with the serial results and counts changed winners and orderings. No prompts, weights, library paths or vectors are saved. The bundled synthetic questions diagnose latency and ranking drift. Use an independent retrieval panel to evaluate relevance.

## 模型时延测试

先按上面的命令在干净进程里各跑一次关闭和开启缓存。神经模型只读本地目录，实际运行时用自己的模型路径。双模型可给定常驻层数 `--resident`，也可以用 `--decoder-mb` 给解码层分配预算。查询合批默认关闭，另加 `--batch-ms 6` 可以测试等待 6 毫秒收集请求的效果。

测试向新库导入 8 条字幕，换只读身份，依次测首查、24 个不同问题、重复提问、4 人同时发同一个新问题，以及 4 人同时发不同问题。报告记录推理次数、延迟、内存和显存峰值，也会逐条比较单独推理和并发推理的向量、首位与前五排序。双模型的一次调用包含两个模型各自的推理。时间从同步检索开始，到拿到排序结果结束。真实网络、工作台、长媒体和大规模向量检索另测。

## CPU measurements with EmbeddingGemma 2

Three fresh processes used the [0.18.1 source](https://github.com/lamp-agent/omnimind/tree/41843560de300243895e68a5d89f571fc2a448e0), [pinned model](gemma.md), BF16, one PyTorch intra-op thread, Ubuntu 24.04 under WSL, Python 3.12.3, PyTorch 2.12.1+cpu and Transformers 5.27.1. Other workloads ran on the same Core i9-13900KF. Use `--device cpu --encoder gemma --gemma /path/to/embeddinggemma-2` and the flags in the table. Each cell gives **P95 milliseconds / encoder calls**.

| Profile | 24 new | 32 repeats | 4 identical | 24 concurrent |
| --- | ---: | ---: | ---: | ---: |
| [`--cache-mb 0`](../benchmarks/results/latency/gemma-cpu-off.json) | 724 / 24 | 596 / 32 | 3,440 / 4 | 2,595 / 24 |
| [`--cache-mb 4`](../benchmarks/results/latency/gemma-cpu-on.json) | 889 / 24 | 14 / 0 | 650 / 1 | 2,937 / 24 |
| [`--cache-mb 4 --batch-ms 6`](../benchmarks/results/latency/gemma-cpu-batch.json) | 568 / 24 | 8 / 0 | 829 / 1 | 2,300 / 6 |

Caching alone preserved every measured score and rank. Batching changed some concurrent scores. Compared with the serial embeddings, the minimum cosine was 0.999960041 and the maximum absolute coordinate difference was 0.001291811. All 24 top-five orders were unchanged on these eight cues. The six batches demonstrate fewer forward passes. Timing varied considerably even between unbatched serial phases. Opening took 3.0–53.2 seconds and first ingestion 39.9–50.6 seconds. Peak process RSS ranged from 1.00 to 1.02 GiB.

同一问题连问 32 次，4 MiB 缓存省去了 32 次推理。四人同时问一个新问题，只调用一次模型。四人问不同问题，允许等待 6 毫秒后，24 个问题用六批完成。浮点分数有差异，这批问题的前五名顺序一致。短问题的串行时延也有明显波动，不能把单次计时差都归给配置变化。这个小库没有测长音视频或百万向量检索。
