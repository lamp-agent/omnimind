# Retrieval encoders

Choose the encoder **before** the first ingest. The same encoder handles indexed evidence and queries. A compatible vector space requires identical model weights, preprocessing and output dimensions. A successful HTTP response or two arrays of the same length cannot establish that compatibility.

| `OMNIMIND_ENCODER` | Where inference runs | Vector | Recommended use |
| --- | --- | --- | --- |
| `local` (default) | CPU, in process, no network or weights | 1,536 | Offline smoke tests, lexical search, media similarity, simple color and frequency queries |
| `gemma` | In process, operator-provided EmbeddingGemma 2 snapshot | 768 | Learned text, image, sound and sampled video retrieval on one machine |
| `e5` | In process, [pinned E5-Omni-7B](e5.md) on a BF16 CUDA GPU | 3,584 | Four modalities with optional layer streaming for limited memory |
| `e5+gemma` | [E5-Omni and EmbeddingGemma 2](e5.md#e5-with-embeddinggemma-2), both in BF16 | 4,352 | Chinese photo retrieval at additional compute and storage cost |
| `wemm` | Operator-provided WeMM-Embedding-Omni Transformers server | 1,024 by default | Learned retrieval with a separately managed checkpoint and joint video/audio inference |

All five return a row per evidence segment. The public adapter checks shape and finiteness and returns normalized `float32` rows. A failed request, incompatible dimensions or a zero vector raises an error. The adapter never mixes a fallback encoder into the current index.

When changing models, choose a fresh `OMNIMIND_HOME`, re-ingest the sources and test the new index before switching traffic. Use the same profile for the API, command line and agent integrations that open that index.

## Offline baseline

The default encoder (`local-v2`) combines signed feature hashing for words, CJK characters, adjacent token pairs and character trigrams with visual and acoustic descriptors. Image features capture color layout, contrast, gradient direction and low-frequency luminance. On a uniform background, the encoder also compares the largest foreground silhouette with geometric templates, such as a ring or a triangle. Audio contributes log-frequency energy, variation and envelope modulation. Sampled frames are pooled by shot, together with the representative image and synchronized waveform.

Local features occupy separate text, image and sound channels. A screenshot query uses the visual portion of a video vector. Normalizing over the requested channels prevents an extra soundtrack from diluting the visual match. The correction is capped at 2× for weak signals. Learned encoders use ordinary cosine similarity over the full vector.

For two waveforms, the local scorer combines two views of the same stored audio features. The original view contributes two thirds of the audio score to preserve spectral peaks in noisy excerpts. A second view contributes one third and balances the square-root spectrum, centered log-band energies, their temporal variation and amplitude modulation. This helps compare environmental sounds with different recordings of a similar timbre. A typed frequency, such as `880 Hz`, is compared directly with energy bins and bypasses this adjustment.

A small English and Chinese vocabulary aligns measurable attributes across channels. Try a red image with `red` or `红色`, or a pure tone with `440 Hz` or `440 赫兹`. A picture or recording can also retrieve related shots without a caption. Complex scenes, natural-language paraphrases and object recognition need a learned encoder. The offline baseline cannot infer who said something, identify a song or transcribe speech. Optional OCR, transcripts and captions can independently enrich the text index. Scores depend on the selected encoder and should not be interpreted as probabilities.

## EmbeddingGemma 2

Install the optional `gemma` dependencies, supply a complete [EmbeddingGemma 2 snapshot](https://huggingface.co/google/embeddinggemma-2) and set these variables in the same shell as the service. The model loads from the local directory. The encoder does not fetch missing weights.

```powershell
$env:OMNIMIND_ENCODER = "gemma"
$env:OMNIMIND_GEMMA_PATH = "D:\models\embeddinggemma-2"
$env:OMNIMIND_GEMMA_DEVICE = "cpu"
$env:OMNIMIND_HOME = ".omnimind-gemma"
```

## WeMM-Embedding-Omni

Use the [upstream Transformers HTTP example](https://github.com/Tencent/WeMM-Embedding#transformers-http). In its own environment, after preparing model dependencies and reviewing the upstream code, start the service from the Tencent checkout. The reference implementation loads checkpoint-supplied code. Use a trusted, pinned revision.

```sh
MODEL=tencent/WeMM-Embedding-Omni-3B uvicorn examples.omni_server:create_app --factory --host 127.0.0.1 --port 8000
```

In the OmniMind process, with a separate data directory:

```powershell
$env:OMNIMIND_ENCODER = "wemm"
$env:OMNIMIND_WEMM_URL = "http://127.0.0.1:8000/embed"
$env:OMNIMIND_WEMM_MODEL = "tencent/WeMM-Embedding-Omni-3B"
$env:OMNIMIND_WEMM_DIMENSIONS = "1024"
$env:OMNIMIND_HOME = ".omnimind-wemm-3b"
```

- The endpoint must implement [Tencent's multipart form contract](https://github.com/Tencent/WeMM-Embedding/blob/main/examples/omni_server.py). The separate vLLM and SGLang JSON protocols use different request formats.
- The model label identifies the index. The reference server chooses its weights at startup and does not report their identity. The label must match the deployed checkpoint. Include a revision in the label if applicable, such as `organization/checkpoint@revision`.
- Use a dimension supported by the chosen checkpoint. The adapter validates the output length on every request.
- WeMM receives the query and the content of each encoded segment. Use a trusted inference service. Non-loopback URLs require HTTPS. `OMNIMIND_WEMM_TOKEN` is optional for a proxy that requires Bearer authorization. The reference server does not provide this proxy.
- Text is posted as form fields. Images use JPEG or PNG and audio uses 16 kHz mono PCM in WAV. Video segments become small MP4s made from their ordered sampled frames. The silent MP4 and corresponding WAV are sent **in one request**, allowing the model to encode the two tracks jointly. Timing follows the shot length with uniform frame spacing. The adapter does not forward the full source video.
- When a segment also has text, its text and media vectors each receive unit length before averaging and normalization. A segment with only a representative image and sound uses the two vectors separately. The adapter does not silently retry failed video requests as image-only records.

### Check a deployed model

From an installed environment with the chosen settings, run this Python smoke test. It makes real inference calls for synthetic inputs. A pass establishes wire compatibility and valid vector shapes. Evaluate retrieval on held-out data separately.

```python
from io import BytesIO

import numpy as np
from PIL import Image

from omnimind.embeddings import Encoder
from omnimind.types import Segment


def frame(color):
    buffer = BytesIO()
    Image.new("RGB", (224, 224), color).save(buffer, "PNG")
    return buffer.getvalue()


wave = (0.1 * np.sin(2 * np.pi * 440 * np.arange(16000) / 16000)).astype("float32")
red, blue = frame("red"), frame("blue")
encoder = Encoder()
rows = encoder.encode([
    Segment(text="a red image", meta={"is_query": True}),
    Segment(modality="image", image=red),
    Segment(modality="audio", audio=wave),
    Segment(modality="video", start=0, end=1, frames=(red, blue), image=red, audio=wave),
])
assert rows.shape[0] == 4
np.testing.assert_allclose(np.linalg.norm(rows, axis=1), 1, atol=1e-5)
print(encoder.name, rows.shape, rows @ rows.T)
```

The network-independent tests in `tests/test_embeddings.py` inspect form bodies with a mock HTTP transport, decode the generated MP4 and WAV, and check failures from malformed responses. They do not measure an upstream model's quality.

## Neural hybrid ranking

For neural backends, hybrid text search weights the sparse score by 0.15 on ordinary descriptions and by 0.62 for a quoted string or compact identifier containing a digit. The rest of the score combines dense similarity and dense rank. This change was motivated by [SciFact results](evaluation.md). Media probes retain their separate fusion weight. Use `--mode dense` for direct similarity or `--mode lexical` for text-only keyword search.

## Matching original media alongside semantics

Choose `OMNIMIND_ENCODER=gemma+signal` or `wemm+signal` with a new `OMNIMIND_HOME`. The neural model handles language and concepts. A second channel uses frames and raw sound to recover close visual and acoustic matches, including shared soundtracks. Captions, filenames and text are excluded from this extra channel. Text-only queries keep the neural similarity.

The storage vector concatenates a unit semantic vector and a 0.45-weighted signal vector, then normalizes the result. The exact scorer normalizes each channel separately. With semantic score *s* and signal similarity *p* clipped to [0,1], it adds `0.9 × clip((p − 0.68) / 0.30, 0, 1) × max(0, p − s)` to *s*. For a sound-only probe and narrow spectra, an additional pitch check can promote a close match despite a high semantic score for unrelated sounds. It compares the 192 log-frequency bands and requires concentrated power in both signals. This heuristic can favor repeated backgrounds, tones or intros. It adds 1,536 float32 values (6 KiB) per segment. [Approximate retrieval](ann.md) shortlists by the concatenated vector and can miss items that exact rescoring would promote. Use exact retrieval for comparison.

## 中文速览

- 默认 `local` 是可离线运行的特征检索基线。支持中英文颜色词、纯色背景上的简单几何图形、指定频率、相似图片和音频片段。以图搜视频时单独比较视觉分量，减轻无关音轨的干扰。复杂语义检索建议使用已训练的模型。
- `e5` 在单张支持 BF16 的 NVIDIA 显卡上运行 [E5-Omni-7B](e5.md)。`OMNIMIND_E5_STREAM=1` 可减少显存占用，同时增加磁盘读取。
- `gemma` 从本地加载 EmbeddingGemma 2。`wemm` 对接上游 Transformers 示例服务的 `/embed` 接口。视频模式将按时间排列的采样帧和同步音轨一起提交，推理服务会接收原始片段内容。
- 切换模型、新版本权重或向量维度时请另建索引。只更改模型标识无法更新推理服务加载的权重。运行上面的样例可检查实际部署的四模态输入是否都可用。
