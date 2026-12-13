# EmbeddingGemma 2 on a local machine

[Google's model](https://huggingface.co/google/embeddinggemma-2) projects text, images, video and audio into the same retrieval space. Use this backend when you need cross-modal meaning, for example a text query for an image or an environmental sound. The default lightweight encoder does not load these weights.

## Photo input

Keep the default `OMNIMIND_IMAGE_INPUT=jpeg` for compatibility, or set `OMNIMIND_IMAGE_INPUT=rgb` before starting a `gemma` or `gemma+signal` process. The latter gives the local encoder the decoded pixels of image files without another lossy encode. This also applies to queries by image file. Orientation, alpha compositing onto white, the 1,280-pixel bound, JPEG previews, enrichment inputs and other file types retain the original processing. Pixels for the local model are passed as a metadata-free, uncompressed RGB raster in memory. At the configured size limit this costs up to about 4.7 MiB per image in addition to decoding, staging and model workspace.

A switch changes future inputs. Old vectors keep their original representation. Reimport an image under the same collection and source to create a new revision. Existing citations and explicit media bindings still target the original revision. Check [the Chinese photo comparison](xm3600-catalog.md) for the measured effect and its limits.

## Explicit setup

Start from a checkout with Python 3.12. Install a PyTorch build appropriate for your machine using the [PyTorch installer](https://pytorch.org/get-started/locally/). A CPU-only example follows.

```sh
python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
python -m pip install -e '.[gemma,dev]'
hf download google/embeddinggemma-2 --revision f9972ac22e696a105c482202646979e33e4b5a1e --local-dir ../models/embeddinggemma-2
```

Use an explicit path to the directory containing `model.safetensors`. The model is about 1.5 GB on disk. Keep weights and indexes outside the public repository. The official checkpoint above is Apache-2.0. Its model file SHA-256 is `197a32965d4b1105faf060417baa899e193fb73cd401f42ec9295234d5553d79`.

### Linux and macOS

```sh
export OMNIMIND_ENCODER=gemma
export OMNIMIND_HOME="$PWD/.omnimind-gemma"
export OMNIMIND_GEMMA_PATH="$PWD/../models/embeddinggemma-2"
export OMNIMIND_GEMMA_DEVICE=cpu
export HF_HUB_OFFLINE=1
export OMNIMIND_GEMMA_TEST_PATH="$OMNIMIND_GEMMA_PATH"
python -m pytest tests/test_gemma.py -q
```

### Windows PowerShell

```powershell
$env:OMNIMIND_ENCODER = "gemma"
$env:OMNIMIND_HOME = ".omnimind-gemma"
$env:OMNIMIND_GEMMA_PATH = (Resolve-Path "../models/embeddinggemma-2").Path
$env:OMNIMIND_GEMMA_DEVICE = "cpu"
$env:HF_HUB_OFFLINE = "1"
$env:OMNIMIND_GEMMA_TEST_PATH = $env:OMNIMIND_GEMMA_PATH
python -m pytest tests/test_gemma.py -q
```

### Check an index

Start the API or CLI in the same environment with a **fresh data directory**. A model change requires rebuilding the index from original files. The encoder name includes a digest of the weights, processor, tokenizer and configuration. Missing files or unavailable model dependencies cause explicit failures. Files are loaded from disk without remote model code. No inference request downloads a snapshot.

Run these commands from the repository root to try the two example notes. The status output should include an encoder name starting with `gemma2:768:`. The dense query looks for a performance rehearsal using Chinese text.

```sh
omnimind status
omnimind ingest examples/library
omnimind search "音乐会什么时候彩排？" --mode dense --limit 2
```

On an otherwise empty index, the first result should be `artist-notes.md`. The note gives the rehearsal time as Wednesday at 3 p.m. Check the returned source and text. The numerical score may vary with hardware and precision.

The [Windows launcher](local.md) uses a separate profile. For its automatic neural mode, install the environment and snapshots at the paths specified in that guide.

Set `OMNIMIND_GEMMA_DEVICE=cuda` or `cuda:0` for a CUDA-enabled PyTorch installation. The backend uses BF16 on compatible NVIDIA GPUs, otherwise FP32. CPU defaults to FP32. Set `OMNIMIND_GEMMA_DTYPE=bfloat16` on a compatible CPU to keep the checkpoint at its stored precision. This reduces weight memory and may cost throughput on hardware without BF16 acceleration. The explicit precision policy is part of the index identity. The CPU model weights alone take approximately 3 GB at runtime. Allow additional memory for the Python runtime, decoded media, intermediate states and the index. Start with one process. Multiple server workers each load a model. On heavily threaded CPUs, try `OMP_NUM_THREADS=4` before starting Python.

## What the vectors represent

- The encoder uses the upstream [task instructions](https://huggingface.co/google/embeddinggemma-2#1-task-specific-prompts) for search and document text, including English and non-English input. Raw media is accepted without a prefix. Captions, extracted page text and transcripts can accompany raw inputs.
- For a video window the processor receives the time-ordered RGB frames and synchronized mono 16 kHz waveform together. A still frame is used when a segment has no frame sequence. Silent video and standalone audio are valid inputs. The index keeps one vector per window. It does not encode an entire movie into one point.
- Each contextual token is projected to 768 dimensions. Mean pooling over non-padding tokens, including any prompt, is followed by L2 normalization. The export is contiguous float32. Text-only inputs can be batched. Images are evaluated individually by default. To improve throughput on a GPU, set `OMNIMIND_GEMMA_BATCH_SIZE=4` for up to four images or sixteen short texts per forward call. The range is 1–8. Long inputs, audio and video windows remain individual to bound peak memory. Numeric differences from padding and reduced precision can affect near-ties.
- Inputs are bounded to 32 pre-sampled video frames, 30 seconds of mono audio, and up to 2,048 text tokens per window. Longer media must be segmented. Text beyond the token budget is omitted from the dense representation. The source and lexical search remain separate. Placeholder strings written in documents are treated as literal text.
- The real checkpoint test is opt-in through `OMNIMIND_GEMMA_TEST_PATH`. It exercises image retrieval with Chinese and English queries, Chinese semantic search, standalone sound, video with and without an audio track, a one-frame final shot and non-padding pooling. It validates that inference runs. Use the benchmark suite to measure ranking on a larger corpus.

## Comparing retrieval quality

Run the [four-modality development suite and ESC-50 protocol](evaluation.md) with the same model directory and explicit dtype to reproduce a comparison. The [Flickr8k protocol](vision.md) compares a text query with photos and a photo query with captions. Record the model revision, device, dtype, batch size and split. Scores on the 100-photo smoke subset and the entire collection use different candidate sets.

The [PE-Video protocol](video.md) checks whether a human caption retrieves the matching silent video. It does not measure the accuracy of event order or timestamps. Opposite transitions between the same two frames can have very similar vectors. For events in separate windows, use [ordered retrieval](server.md) to check their order explicitly. In a two-clip regression test with the same colors in reverse order, both the lightweight encoder and CPU Gemma recovered the correct clip in each direction. Check the original clip for events within one window.

For a local diagnosis, keep the semantic run under `OMNIMIND_ENCODER=gemma` and use a different index for `gemma+signal`. The latter adds an independent visual and acoustic similarity channel. This is useful when you seek an excerpt of a known recording or video. A similar sound and a matching phrase can be different retrieval tasks.

## 中文说明

该后端使用本地的 Google EmbeddingGemma 2 权重，将文字、图片、原始声音以及带音轨的视频片段编码到统一的 768 维向量空间。上面的命令会下载指定版本，随后可以全程离线运行。替换模型后请使用独立的数据目录重新建库。启用 `OMNIMIND_GEMMA_TEST_PATH` 后，测试会执行真实的四模态推理。通过功能测试只说明推理链路可用，检索质量还需按场景评测。

Windows 用户可参考[本地启动指南](local.md)安装双击启动所需的环境和权重。用命令行单独测试时，先运行 `omnimind status` 检查当前编码器，再按上面的示例导入文件并搜索。如果问题涉及视频动作的先后顺序，请打开命中的原始片段核对。
