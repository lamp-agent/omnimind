# Reading and listening to source media

OmniMind can add OCR, time-aligned speech and optional visual descriptions to each segment **before** sparse and dense indexing. Original files, image previews, sampled frames and audio remain available to the other retrieval paths. These options are off by default. Enable only the channels useful for your collection.

## Run locally

Install into the Python environment that runs OmniMind, from the repository root.

```sh
python -m pip install -e ".[ocr,asr]"
```

- The [RapidOCR ONNX package](https://pypi.org/project/rapidocr-onnxruntime/) includes the Chinese and English PP-OCRv4 weights. On minimal Linux images, your OpenCV build may require the platform's shared GL and GLib runtime libraries.
- [Faster Whisper](https://github.com/SYSTRAN/faster-whisper) takes a local multilingual CTranslate2 model directory. The example downloads the public [tiny model](https://huggingface.co/Systran/faster-whisper-tiny), pinned for a short CPU smoke test. For quality evaluation compare a larger multilingual checkpoint on representative recordings. Model names ending in `.en` are English-only.

```sh
hf download Systran/faster-whisper-tiny --revision d90ca5fe260221311c53c58e660288d3deb8d356 --local-dir ./work/whisper-tiny
```

The command above requires the Hugging Face CLI and internet access. For offline deployment, copy the prepared directory, including its tokenizer and vocabulary. OmniMind requires local model files and does not initiate downloads.

Set environment variables in the process that **imports** the files. Restart a running server after changing these settings, then ingest the affected sources again. Existing evidence remains as previously indexed until reprocessed.

| Variable | Example | Effect |
| --- | --- | --- |
| `OMNIMIND_OCR` | `1` | Recognize text on image and rendered document previews and on each video's representative frame. |
| `OMNIMIND_OCR` | `frames` | Also inspect up to eight sampled frames per video segment to catch short-lived captions. This increases compute and metadata size. |
| `OMNIMIND_ASR_MODEL` | `./work/whisper-tiny` | Enable speech recognition on mono 16 kHz audio and video soundtracks using CPU int8 inference. |
| `OMNIMIND_ASR_LANGUAGE` | `zh` or `en` | Force a language. Unset to detect language per speech window. |
| `OMNIMIND_VLM_URL` | `http://127.0.0.1:8001/v1/chat/completions` | Send representative images to a local OpenAI-compatible vision endpoint. |
| `OMNIMIND_VLM_MODEL` | The model ID served at that URL | Required together with the URL. |

Use a separate local model process that accepts image data URLs. The caption client accepts only loopback hosts, strips image metadata, ignores environment proxies, and refuses redirects. Check how your server handles and logs media. A local server can itself forward data to another provider. No caption requests run unless configured.

Example using a file you are authorized to process:

```python
import os
from pathlib import Path

from omnimind.core import KnowledgeBase
from omnimind.types import Principal

os.environ["OMNIMIND_OCR"] = "frames"
os.environ["OMNIMIND_ASR_MODEL"] = "./work/whisper-tiny"
kb = KnowledgeBase(Path("work/enriched-demo"))
user = Principal("demo", frozenset({"talks"}), write=True)
kb.ingest(user, Path("presentation.mp4"), "talks")
for hit in kb.search(user, "project timeline", collection="talks"):
    print(hit["title"], hit["start"], hit["end"], hit["text"][:150])
    print(hit["meta"].get("utterances", []))
```

## Evidence and accuracy

- `meta.ocr` stores recognized lines. `meta.ocr_regions` preserves text, a model score, and `quad`, four normalized `[x, y]` corners in preview coordinates with the origin at the top left. A video's `time` value is in seconds on the source clock. Recognition scores below 0.60 are filtered out. Scores are model outputs, not independently calibrated probabilities.
- `meta.transcript`, `meta.language` and `meta.utterances` keep the transcript and timing. Each utterance includes text, absolute start/end seconds and aligned words when available. The timestamp estimates can drift. Silence and voice activity filtering can remove quiet speech.
- Within one input batch, contiguous video shots are transcribed jointly for up to 28 seconds to retain context around camera cuts. Each aligned word is assigned once using its midpoint. Displayed bounds are clipped to the selected shot. Audio-only windows may overlap deliberately, so concatenating all search hits will repeat some audio.
- `meta.caption` is generated text. Treat every enrichment as a search aid, and verify consequential answers against the cited source. In particular, a caption may omit or invent a detail, and a transcript cannot represent background sounds faithfully.
- The segment keeps native text and adds nonduplicate recognition results. Identical frames within a batch share inference. The per-batch result cache ends at the file batch boundary. Call `Enricher.enrich` directly only with ordered segments from one file.
- Missing requested model packages, invalid configuration, or a failing caption endpoint raise errors. Ingestion should report the failure instead of silently creating a partial index.

## Verify with real models

The offline unit suite uses deterministic fixtures. For additional checks supply a local image and a short **16 kHz mono PCM16 WAV** with known content. Choose expected substrings from your source material. These tests do not publish your files.

```powershell
$env:OMNIMIND_TEST_OCR_IMAGE = "./work/slide.png"
$env:OMNIMIND_TEST_OCR_EXPECT = "全模态知识库"
$env:OMNIMIND_TEST_ASR_MODEL = "./work/whisper-tiny"
$env:OMNIMIND_TEST_ASR_AUDIO = "./work/meeting.wav"
$env:OMNIMIND_TEST_ASR_LANGUAGE = "en"
$env:OMNIMIND_TEST_ASR_EXPECT = "tomorrow morning"
python -m pytest tests/test_enrich.py -q
```

These checks validate model integration and timestamp bounds on the supplied material. To measure accuracy separately, use held-out labeled data and report character error rate for Chinese, word error rate for English, timestamp drift and end-to-end retrieval recall.

## 中文使用说明

在项目目录执行 `python -m pip install -e ".[ocr,asr]"`。OCR 模型随依赖安装。语音识别使用本地多语言 CTranslate2 模型，前文的 `hf download` 命令用于提前准备测试模型。正式选型建议另取中文口音、噪声和录音设备不同的样本做盲测。

```powershell
$env:OMNIMIND_OCR = "frames"
$env:OMNIMIND_ASR_MODEL = "./work/whisper-tiny"
$env:OMNIMIND_ASR_LANGUAGE = "zh"
```

在同一终端启动服务或执行导入。混合语种的资料可省略最后一项，让模型自动判断。文档扫描件和图像会保留文字坐标，视频可检索镜头字幕、页面文字和讲解词，录音与视频的发言都映射到文件时间轴。若只想识别每段视频的代表帧，设为 `OMNIMIND_OCR=1` 可减少计算量。修改配置后，需要重新导入对应资料。

三种增强默认均关闭。可选的视觉描述需要本机兼容图像输入的服务，同时配置 `OMNIMIND_VLM_URL` 和 `OMNIMIND_VLM_MODEL`。描述、识别文字和词级时间戳都可能有误，请通过原始文件、页码或片段复核。
