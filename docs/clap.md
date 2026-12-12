# Local sound retrieval with CLAP

Use this optional channel to find recordings or video soundtracks from descriptions such as “a dog barking in the distance”. It compares a text embedding to the original sound. For words spoken in a recording, the [transcription guide](enrich.md) covers a different search need. English prompts are a useful starting point. [Local translation](translation.md) is available for Chinese queries.

## Choose a mode

`OMNIMIND_AUDIO_MODE` controls the sound channel independently of `OMNIMIND_ENCODER`, which selects the main index. The two settings use separate stored vectors.

| Mode | Text query with audio or video in scope |
| --- | --- |
| `off` | Default. Use the main index. |
| `clap` | Rank by CLAP sound similarity alone. Silent records have no sound score. |
| `hybrid` | Score every authorized audible window with both encoders before truncating the ranking. Combine the two similarities using 30% main and 70% CLAP weight. Keep the higher of this combined score and the main score for video. |

The sound channel applies to text queries in dense and hybrid search. Lexical search, queries by file or evidence ID, and scopes excluding audio and video use the existing paths. The search option `--mode dense` excludes the lexical ranking step. It can still use both encoders when `OMNIMIND_AUDIO_MODE=hybrid`.

Both similarities are clipped to the interval [0, 1] before mixing. In this mode a digitally silent audio-only window has no acoustic score. Its filename and any indexed text remain eligible for keyword matching when using hybrid search. A silent video can still match a visual description through the main encoder. A zero sound score does not imply that a recording is irrelevant to all queries.

## Install and verify a snapshot

The [LAION CLAP HTSAT unfused model card](https://huggingface.co/laion/clap-htsat-unfused) lists Apache-2.0. Download the [pinned revision](https://huggingface.co/laion/clap-htsat-unfused/tree/8fa0f1c6d0433df6e97c127f64b2a1d6c0dcda8a) once. Keep the local files outside your published sources. PyTorch's [installer](https://pytorch.org/get-started/locally/) can help select a CPU or CUDA wheel. These example commands use PowerShell from a checkout with a Python environment already activated.

```powershell
python -m pip install -e ".[clap,dev]"
$env:OMNIMIND_CLAP_PATH = Join-Path $PWD "models/clap-htsat-unfused"
hf download laion/clap-htsat-unfused --revision 8fa0f1c6d0433df6e97c127f64b2a1d6c0dcda8a --local-dir $env:OMNIMIND_CLAP_PATH
```

LAION publishes a 614,525,833-byte `pytorch_model.bin`. With this format the adapter requires the SHA-256 digest below and uses PyTorch's weights-only loading. The preferred format is `model.safetensors`. To create it before first indexing, run this short Python script in the same environment. Keep the tokenizer and processor files alongside the weights. Conversion needs about 615 MB of extra disk space.

```python
import hashlib
import os
from pathlib import Path

import torch
from safetensors.torch import save_file

root = Path(os.environ["OMNIMIND_CLAP_PATH"])
target = root / "model.safetensors"
if target.exists():
    raise FileExistsError(target)
source = root / "pytorch_model.bin"
with source.open("rb") as stream:
    sha = hashlib.file_digest(stream, "sha256").hexdigest()
if sha != "1cd3c601bc4afe0fa87be3de4c13dd2cfadd249fac1e29acf74a9b296c3219bb":
    raise ValueError("Unexpected CLAP checkpoint")
state = torch.load(source, map_location="cpu", weights_only=True)
save_file({k: v.contiguous() for k, v in state.items()}, target, metadata={"format": "pt"})
```

The adapter prefers the safetensors file whenever present. Its identity includes a digest over the selected weights, configuration, preprocessing, vocabulary, merges and tokenizer files. Changing from a binary to safetensors changes that digest even when the tensors are equivalent. Rebuild the sound channel after such a change. A trusted, read-only local snapshot is recommended. Loading uses explicit Transformers classes, local files only, and no repository-supplied Python code.

## Fill an existing library

Set `OMNIMIND_HOME`, main encoder, tenant and authorization exactly as for the existing library. The following example uses an existing collection named `inbox`. Use a write-enabled identity to run the backfill. Newly ingested files get their sound vectors during ingestion when the channel is enabled.

```powershell
$env:HF_HUB_OFFLINE = "1"
$env:OMNIMIND_CLAP_DEVICE = "cpu"
$env:OMNIMIND_CLAP_BATCH_SIZE = "4"
$env:OMNIMIND_CLAP_TEST_PATH = $env:OMNIMIND_CLAP_PATH
python -m pytest tests/test_clap.py -q
omnimind audio-index -c inbox
$env:OMNIMIND_AUDIO_MODE = "hybrid"
omnimind status
omnimind search "the sound of waves on a beach" -c inbox --mode dense --modality audio
```

The resumable `audio-index` command reads the original recordings for the authorized scope. It can run before switching on the channel. For each file it verifies the stored SHA-256 digest, decodes the source in playback order and checks the resulting positions and timestamps against the catalog. If these no longer agree, inspect the original file and re-ingest it before retrying. Include `--history` for retained historical versions. If a requested scope contains missing or outdated expert vectors, complete the backfill for that scope before searching. The main index can be reused.

Check the `sound_index` object in `omnimind status` while the channel is enabled. Its `pending` count covers all visible current collections. A silent window counts toward `indexed` but does not increase `audible`. A run scoped to `inbox` can leave pending windows in other collections.

## Inputs and resource use

- The adapter encodes plain text without a task prefix. It uses the checkpoint tokenizer with a 512-token limit. Video contributes only its soundtrack to this channel. Frames, subtitles and transcripts do not stand in for sound.
- Input is finite mono float32 at 16 kHz. Polyphase resampling converts it to the model's 48 kHz clock. This cannot restore frequencies lost in the original 16 kHz representation. Short windows repeat as many whole copies as fit and use zero padding for the remaining time.
- The media reader normally emits up to eight seconds of audio per window. A direct input over ten seconds is split deterministically into nonoverlapping windows before feature extraction. Their embeddings are weighted by unpadded duration and normalized. Split inputs over 30 seconds before calling the adapter.
- Each nonempty vector contains 512 FP32 components and takes 2,048 bytes before catalog overhead. Missing audio, an empty waveform, digital silence and unsupported inputs produce zero rows, stored as absent scores.
- `OMNIMIND_CLAP_DEVICE` defaults to `cpu` and accepts `cuda` or `cuda:N`. The batch size defaults to four, with a range of one to eight. Both device types use FP32. Use a smaller batch to reduce temporary memory.
- In a local eight-clip smoke test, CPU peak process working set was 1,284 MiB with four threads. The CUDA run peaked at about 806 MiB of allocated PyTorch GPU memory. These observations exclude the main embedding model. Leave headroom for other models, workloads and driver allocations. Check [the audio evaluation](audio-evaluation.md) for retrieval measurements and caveats.

The [LAION CLAP paper](https://arxiv.org/pdf/2211.06687) discusses Freesound and FSD50K in the dataset appendix. Public sound collections may overlap with model training data. Use recordings outside those collections when testing how well the system generalizes to your acoustic environment.

## 中文速览

CLAP 适合按声音描述查录音或视频音轨。首次使用时请保持原资料库、租户和主编码器不变，配置本地 CLAP 路径，运行 `omnimind audio-index -c inbox` 补齐该集合。日常检索可以将 `OMNIMIND_AUDIO_MODE` 设为 `hybrid`。系统先对有声音的授权片段逐条融合打分，再取排名靠前的结果。纯音频中的全零静音片段没有声学分，文件名与索引文本仍可通过关键词匹配。无声视频仍可通过主模型检索画面。只想按声音打分时可切换到 `clap`。中文描述可选用[本地翻译](translation.md)，逐字查找说话内容可使用[转写](enrich.md)。
