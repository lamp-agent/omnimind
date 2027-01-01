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

Choose `--resident N` for an explicit count from 0 to 28, or a positive `--decoder-mb` for a device-aware limit. E5 always uses the streamed decoder here. Record the actual `resident_layers`. To keep additional layers in host RAM, add `--host-mb 4096`. Use `--cuda-limit-percent 78` to cap the PyTorch allocator at 78% of the GPU during the test. The default leaves the allocator unchanged. For short concurrent questions repeat a neural run with `--batch-ms 6`. To isolate vector-only ranking set `--mode dense` in both runs.

Each report is written to a temporary file in the output directory. The final name appears only after writing succeeds. An existing file wins even if another process creates it during the run. On POSIX use a filesystem that supports hard links. A forced stop can leave a `.tmp` file. Only compare the completed JSON files.

## Compare cache settings or decoder residency

For a cache or batching comparison, use `--compare` and change one setting between runs. Both reports must agree on the OmniMind version, encoder, software environment, device and workload. The comparison also checks GPU capacity, decoder budget and actual resident layer count. The same budget can select different layer counts when available GPU memory changes. Earlier reports in this format can still be compared within each version.

To compare two E5 memory configurations, keep the query cache and batching settings fixed. For example, after the dual run above, compare its automatic budget with a fixed count that fits your GPU.

~~~sh
python -m benchmarks.encoder_latency --encoder e5+gemma --device cuda --gemma models/embeddinggemma-2 --e5 models/e5-omni-7B --resident 4 --output work/dual-fixed.json
python -m benchmarks.encoder_latency --compare work/dual.json work/dual-fixed.json --compare-residency
~~~

Each phase lists the requested `decoder_budget_mb`, `host_budget_mb` and observed `resident_layers`, `host_layers` in file order. Both comparisons require identical recorded CUDA limits. Use the explicit flag for a cap. Older reports and runs without the flag do not record external limits. A zero `decoder_budget_mb` uses the fixed GPU count. With G layers on the GPU and H in host RAM, a subsequent decoder group reads 28 − G − H layers from the checkpoint and transfers 28 − G layers to the GPU. Each layer is about 445 MiB. See the [E5 memory guide](e5.md#choose-a-decoder-memory-budget) before choosing a fixed count.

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

先按上面的命令在干净进程里各跑一次关闭和开启缓存。神经模型只读本地目录，实际运行时用自己的模型路径。双模型可给定常驻层数 `--resident`，也可以用 `--decoder-mb` 给解码层分配显存预算。另加 `--host-mb 4096` 可以在主机内存保留部分或全部剩余层。`--cuda-limit-percent 78` 将本次测试的 PyTorch 显存分配上限设为 78%。默认保持原状，旧报告和未传这个参数的报告都没有记录外部限额。查询合批默认关闭，另加 `--batch-ms 6` 可以测试等待 6 毫秒收集请求的效果。

比较缓存或合批时用 `--compare`，每次只改一项。程序会核对软件版本、模型、测试问题、设备、显存容量、解码层预算和实际常驻层数。即使预算相同，其他应用占用显存也可能改变常驻层数。两种比较都要求显式传入的显存上限一致。要单独测 E5 显存或主机内存配置的影响，可按上面的示例加 `--compare-residency`，两轮保持缓存容量和合批等待时间一致。结果按文件顺序列出预算和实际层数。显存预算为 0 表示使用固定层数。假设显存保留 G 层，主机内存保留 H 层，每组解码从第二组起还需从文件读 28 − G − H 层，向显卡传 28 − G 层，每层约 445 MiB。

每次指定新的输出文件名。完整报告写好后才会出现在指定位置，已有结果会保留。强制结束可能留下同目录的 `.tmp` 临时文件，请只用正式的 JSON 文件比较。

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

## CPU with the default Gemma precision

Use `--encoder gemma --device cpu --gemma /path/to/embeddinggemma-2 --gemma-dtype float32` with the [0.22.0 benchmark](https://github.com/lamp-agent/omnimind/tree/45a2990aeb3cfa6551e161c38569297b2052b4d4). Each process used one PyTorch thread, the same host and the software versions above. Each row measures a separate process. The comparison command rejects different encoder fingerprints, platforms and PyTorch thread counts.

| Profile | 24 new | 32 repeats | 4 identical | 24 concurrent |
| --- | ---: | ---: | ---: | ---: |
| [No cache](../benchmarks/results/latency/gemma-cpu-fp32-off.json) | 643 / 24 | 429 / 32 | 929 / 4 | 1,185 / 24 |
| [4 MiB](../benchmarks/results/latency/gemma-cpu-fp32-on.json) | 418 / 24 | 11 / 0 | 391 / 1 | 1,326 / 24 |
| [4 MiB, 6 ms batch wait](../benchmarks/results/latency/gemma-cpu-fp32-batch.json) | 311 / 24 | 4 / 0 | 295 / 1 | 949 / 6 |

The cells give P95 milliseconds and encoder calls. With FP32 the process peaked at 4.85 GiB of resident memory. Opening took 50.8–61.5 seconds and indexing the eight cues took 46.7–83.4 seconds. Cache hits preserved all scores. Batched concurrent embeddings differed by up to 0.000000119 in one coordinate without changing any top-five order. The runs shared the machine with other jobs, so similar workloads can show different timings.

All three profiles ranked the intended cue first on 23 of 24 new queries. The visitor question used for the repeat phase missed its target on every run, as did a separate cold question about lunch hours. Repeating the same question measures avoided computation, including when the cached vector leads to the wrong result.

CPU 默认精度是 FP32。小样本里 24 个新问题有 23 个首条命中。连问 32 次的访客问题和冷启动时的用餐问题都没有排对第一条。缓存省掉了重复推理，也保留了原有误差。上面的时延只覆盖检索，不包含下载、启动、入库和大模型生成。

## RTX 4090 with EmbeddingGemma 2

These fresh processes ran the [0.25.0 probe](https://github.com/lamp-agent/omnimind/tree/cad3e3f4f7bb1a3d560001611e346f98940639c2) on a shared Windows machine with an NVIDIA GeForce RTX 4090 (24 GiB), Python 3.12.10, PyTorch 2.12.1+cu130 and Transformers 5.27.1. Use `--device cuda --encoder gemma --gemma models/embeddinggemma-2` and the options in the table. This test uses BF16 and eight short subtitles. Each cell gives **P95 milliseconds / model calls**.

| Profile | 24 new | 32 repeats | 4 identical | 24 concurrent |
| --- | ---: | ---: | ---: | ---: |
| [`--cache-mb 0`](../benchmarks/results/latency/gemma-4090-off.json) | 126.5 / 24 | 107.9 / 32 | 343.0 / 4 | 354.6 / 24 |
| [`--cache-mb 4`](../benchmarks/results/latency/gemma-4090-on.json) | 98.4 / 24 | 3.5 / 0 | 112.4 / 1 | 393.8 / 24 |
| [`--cache-mb 4 --batch-ms 6`](../benchmarks/results/latency/gemma-4090-batch.json) | 146.3 / 24 | 3.5 / 0 | 103.4 / 1 | 92.6 / 6 |

Peak reserved GPU memory was 1.47 GiB in all three runs. First ingestion took 13.9–60.2 seconds, with the first search taking 176–230 ms. The uncached run and the two cached runs were separated by a host restart. Load varied, so use the model call counts to assess how much computation was avoided. Without batching, enabling the cache preserved all score fingerprints. With batching, concurrent vectors had a minimum cosine of 0.999955983 against serial vectors. Scores changed and all top-five orders stayed the same.

The intended subtitle came first on 23 of the 24 new questions in each run. The one miss was also the question repeated 32 times. A quick repeat can still return an irrelevant result.

同一新问题并发提交四次，开启 4 MiB 缓存后只推理一次。四人同时提出不同问题时，允许等 6 毫秒，24 个问题分成 6 批，前五名顺序与串行检索一致。新问题有 23 道首位命中，另 1 道首位错误。这道题恰好也是重复提问用例，缓存把延迟降到 3.5 毫秒，也保留了原来的错误排序。该测试不含长媒体处理、网络或大库扫描。

## RTX 4090 on Ubuntu under WSL · 双语短字幕

[Source for 0.47.0](https://github.com/lamp-agent/omnimind/tree/3612c0439ef0a24b9c947d3617c7841bd59968ba) · Python 3.12.3 · Ubuntu 24.04 under WSL · RTX 4090 · PyTorch 2.12.1+cu130 · Transformers 5.27.1 · NumPy 2.5.5 · BF16

The eight subtitle cues and questions are the same as above. Each profile uses a fresh process with one PyTorch CPU thread. All queries search the built-in lexical index and the selected encoder's vectors. Cells give **P95 milliseconds / model calls**. A 6 ms batch wait applies to new embeddings. With the cache enabled, simultaneous identical requests share a pending computation. Results include the lookup and ranking work inside `kb.search`. They exclude HTTP, a language model response and playback.

### EmbeddingGemma 2

| Profile | 24 new | 32 repeats | 4 identical | 24 concurrent |
| --- | ---: | ---: | ---: | ---: |
| [No cache](../benchmarks/results/latency/gemma-4090-wsl-off.json) | 74.5 / 24 | 74.3 / 32 | 281.1 / 4 | 293.2 / 24 |
| [4 MiB](../benchmarks/results/latency/gemma-4090-wsl-on.json) | 83.3 / 24 | 1.5 / 0 | 73.2 / 1 | 279.1 / 24 |
| [4 MiB, 6 ms batch wait](../benchmarks/results/latency/gemma-4090-wsl-batch.json) | 115.4 / 24 | 1.6 / 0 | 87.0 / 1 | 92.9 / 6 |

The process allocator was limited to 22% of device memory. Peak reserved memory was 1,508 MiB in all three runs. Turning on the cache preserved the score digests. With batching only the concurrent score digest changed. The top five stayed in the same order in all trials. The same 23 of 24 new questions had the correct first hit. The 32 repeats were all of the miss. These runs used the same machine at different times. Use the settings within each block to estimate trade-offs on similar inputs.

在这组短字幕上，Gemma 的新问题有 23/24 题首位命中。重复提问的那道题首位始终不对，开启 4 MiB 查询缓存后，32 次重复提问无需重新编码。四个相同的新问题同时到达时，只编码一次。允许等候 6 毫秒后，24 个并发请求的编码调用从 24 次减为 6 次，P95 从 279.1 毫秒降到 92.9 毫秒。分批会改变少量分数，这里没有改变排序。单人连续提交不同问题时，等候会增加延迟。

### E5 + Gemma without a host cache

With 19 decoder layers on the GPU, a 14,000 MiB decoder budget and a 78% process allocator limit, the remaining layers were read from files. Compare [immediate execution](../benchmarks/results/latency/dual-4090-wsl-on.json) and [a 6 ms wait](../benchmarks/results/latency/dual-4090-wsl-batch.json) on 0.47.0. P95 for new questions was 4,087 and 3,740 ms. For 24 distinct questions at four-way concurrency, the wait reduced model calls from 24 to 6 and P95 from 16,288 to 3,080 ms. Two top-five lists changed below first place.

0.47.0 双模型保留 19 层在显存，其他层按需读文件。合批后，四路并发的 P95 仍有 3.08 秒。下表在 0.49.0 内分别测量了从文件和从内存读取的表现。

## E5 on RTX 4090 · 主机缓存和合批

[Source for 0.49.0](https://github.com/lamp-agent/omnimind/tree/c1701c84ac937212cc86430e6bb478ddc947fedf) · [E5 memory guide](e5.md#choose-a-decoder-memory-budget) · [Eight-cue workload](#reading-a-report)

Each row links to one fresh process on the RTX 4090 under Ubuntu 24.04 in WSL. Both encoders used BF16. Python 3.12.3, PyTorch 2.12.1+cu130, Transformers 5.27.1, NumPy 2.5.5, one PyTorch CPU thread. The 4 MiB query cache, hybrid search and 78% PyTorch allocator limit stayed fixed. For the host-cache comparison, only the host budget changed. The batch delay was zero in both arms. A 14,000 MiB decoder budget retained 19 layers with both models and 24 with E5 alone. The 25-layer alternative uses a fixed count.

The first numeric column counts decoder layers retained on **GPU + host**. Wait is the batch delay in milliseconds. The next four columns give P95 in milliseconds. *Read* counts all process reads including the OS page cache, imports, weight verification and ingestion. It measures Linux `rchar`, which can be much larger than physical disk traffic. RSS is peak process RAM. GPU is peak memory reserved by PyTorch.

| Model and report | Layers | Wait | New | Repeat | Same ×4 | Parallel | Read GiB | RSS GiB | GPU MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [E5 + Gemma](../benchmarks/results/latency/host/dual-4090-wsl-on.json) | 19 + 0 | 0 | 3,318.5 | 2.6 | 3,116.3 | 17,017.3 | 229.3 | 3.2 | 14,088 |
| [E5 + Gemma](../benchmarks/results/latency/host/dual-4090-wsl-fixed.json) | 25 + 0 | 0 | 1,192.2 | 2.1 | 1,046.1 | 4,646.8 | 99.0 | 3.3 | 16,788 |
| [E5 + Gemma](../benchmarks/results/latency/host/dual-4090-wsl-host.json) | 19 + 9 | 0 | 679.0 | 1.2 | 607.3 | 2,599.3 | 33.9 | 7.2 | 14,088 |
| [E5 + Gemma](../benchmarks/results/latency/host/dual-4090-wsl-hostbatch.json) | 19 + 9 | 6 | 821.2 | 1.7 | 724.2 | 801.5 | 33.9 | 7.0 | 14,110 |
| [E5](../benchmarks/results/latency/host/e5-4090-wsl-on.json) | 24 + 0 | 0 | 1,455.8 | 1.4 | 1,417.1 | 5,232.0 | 119.3 | 2.0 | 15,050 |
| [E5](../benchmarks/results/latency/host/e5-4090-wsl-host.json) | 24 + 4 | 0 | 311.2 | 1.0 | 250.3 | 1,129.4 | 32.5 | 3.1 | 15,050 |
| [E5](../benchmarks/results/latency/host/e5-4090-wsl-hostbatch.json) | 24 + 4 | 6 | 315.0 | 1.5 | 289.6 | 336.0 | 32.5 | 3.3 | 15,056 |

With the dual encoder, keeping the remaining nine layers in RAM cut P95 for a new question by **79.5%**. The change from 24 + 0 to 24 + 4 with E5 alone cut it by **78.6%**. With batching off, changing only where weights were kept preserved the five reported score digests and every top-five list within each model. The host memory setting is opt-in. These runs shared the desktop with other processes and used short inputs. Test large images and audio separately.

With batching, four workers issued 24 different requests in six model calls. The top result stayed the same in every case. Three E5 lists changed order below the first result. Two dual lists changed, including one replacement in fifth place. In every run, four concurrent copies of a new question shared a single invocation, and 23 of 24 distinct questions were correct at rank one. All 32 repetitions replayed the same miss.

Opening took 17.7–54.5 seconds. Adding eight cues took another 21.9–51.9 seconds, including initial model loading. Both times depend on the file cache and load on the machine. The search percentiles apply after ingestion and exclude network access and answer generation.

~~~sh
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -m benchmarks.encoder_latency --encoder e5+gemma --device cuda --e5 models/e5-omni-7B --gemma models/embeddinggemma-2 --cuda-limit-percent 78 --decoder-mb 14000 --output work/from-file.json
python -m benchmarks.encoder_latency --encoder e5+gemma --device cuda --e5 models/e5-omni-7B --gemma models/embeddinggemma-2 --cuda-limit-percent 78 --decoder-mb 14000 --host-mb 4096 --output work/from-ram.json
python -m benchmarks.encoder_latency --compare work/from-file.json work/from-ram.json --compare-residency
~~~

For the batched run, add `--batch-ms 6` to the second invocation and write a new output file. Compare it with `work/from-ram.json` using `--compare` without `--compare-residency`. For E5 alone, replace `--encoder e5+gemma` with `--encoder e5` and omit `--gemma models/embeddinggemma-2`. To test the fixed layer setting, replace `--decoder-mb 14000` with `--resident 25` in the first invocation if the GPU has room for the model and inputs.

### 如何选择

表中每行都链接到原始结果。层数依次表示常驻显存和主机内存的解码层数。等待时间与四项 P95 均以毫秒计，依次测 24 个新问题、32 次重复、4 人同时问同一个新问题和 4 路并发的 24 个不同请求。读取量是进程累计读取的字节数，包含命中系统缓存的内容。最后两列分别是进程内存峰值和 PyTorch 预留显存峰值。

- 双模型保留 19 层在显存、9 层在主机内存时，新问题的 P95 从 3,319 降至 679 毫秒，进程内存峰值从 3.2 增至 7.2 GiB。E5 单模型保留 24 层在显存，另 4 层从文件改为从内存读取，P95 从 1,456 降至 311 毫秒。只改变权重存放位置时，同一模型各阶段的分数摘要和前五名完全相同。
- 有多路短问题时可试 6 毫秒合批。双模型并发 P95 从 2,599 降至 801 毫秒，E5 单模型从 1,129 降至 336 毫秒。两者的模型调用都从 24 次减少到 6 次。首条结果保持不变，双模型有 2 题、单模型有 3 题的前五名发生变化。单人逐题提问时，等待可能增加延迟。
- 每轮 24 个不同问题里有 23 个首位命中。重复测试恰好选中了检索首位未命中的那道题，32 次都沿用原排序。打开模型耗时 17.7 至 54.5 秒，导入八条字幕又用去 21.9 至 51.9 秒。上表单独测入库后的检索，无法据此推断大库、长录音或视频的整体耗时。
