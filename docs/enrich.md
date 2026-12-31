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
- Within one input batch, contiguous shots or audio windows are transcribed jointly for up to 28 seconds to retain context across cuts. Each sample is decoded once within that group. Words are assigned by their midpoints, with bounds clipped to the relevant segment. Audio-only windows may overlap deliberately, so adjacent hits can share words.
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

## Public English speech diagnostic

The [73-clip LibriSpeech validation excerpt](https://huggingface.co/datasets/hf-internal-testing/librispeech_asr_dummy/tree/5be91486e11a2d616f4ec5db8d3fd248585ac07a/clean) contains a single speaker reading three chapters. Original corpus by Vassil Panayotov, Guoguo Chen, Daniel Povey and Sanjeev Khudanpur, [OpenSLR 12, CC BY 4.0](https://www.openslr.org/12/). The evaluator uses a temporary copy of the audio and publishes aggregate measurements only.

Use the pinned Whisper tiny model above and run from the repository root.

```sh
python -m pip install -e ".[asr]" "duckdb>=1.2" "rapidfuzz>=3"
hf download hf-internal-testing/librispeech_asr_dummy clean/validation-00000-of-00001.parquet --repo-type dataset --revision 5be91486e11a2d616f4ec5db8d3fd248585ac07a --local-dir ./work/speech
python tests/test_enrich_librispeech.py --corpus ./work/speech/clean/validation-00000-of-00001.parquet --model ./work/whisper-tiny --independent
python tests/test_enrich_librispeech.py --corpus ./work/speech/clean/validation-00000-of-00001.parquet --model ./work/whisper-tiny
hf download Systran/faster-whisper-base.en --revision 3d3d5dee26484f91867d81cb899cfcf72b96be6c --local-dir ./work/whisper-base.en
python tests/test_enrich_librispeech.py --corpus ./work/speech/clean/validation-00000-of-00001.parquet --model ./work/whisper-base.en
```

[The evaluator](../tests/test_enrich_librispeech.py) verifies the Parquet digest, indexes every FLAC under a numeric filename and keeps the human transcript out of the index. Each query takes the middle four words, or the entire shorter transcript, from that reference. Hit@K counts queries whose source file occurs in the first K segments. MRR@5 averages reciprocal rank, assigning zero to misses. The transcript word error rate (WER) is total edit distance divided by 1,150 reference words. Tokenization lowercases English letters and digits, retaining internal apostrophes. The scorer collapses exact overlaps of up to five words at segment boundaries, which can also collapse natural repetitions. Timing and that normalization differ from official LibriSpeech evaluations.

CPU measurements on Windows with Python 3.12, faster-whisper 1.2.1, CTranslate2 4.9.2, four int8 threads, English forced, local-v2 embeddings and no reranker.

| ASR model and context | WER | Search | Hit@1 | Hit@5 | MRR@5 |
|---|---:|---|---:|---:|---:|
| Tiny, independent windows | 14.09% | Lexical | 67/73 | 70/73 | 0.93425 |
| Tiny, independent windows | 14.09% | Dense | 66/73 | 73/73 | 0.94452 |
| Tiny, independent windows | 14.09% | Hybrid | 68/73 | 73/73 | 0.95822 |
| Tiny, joint windows | 11.91% | Lexical | 67/73 | 70/73 | 0.93607 |
| Tiny, joint windows | 11.91% | Dense | 66/73 | 72/73 | 0.94110 |
| Tiny, joint windows | 11.91% | Hybrid | 68/73 | 72/73 | 0.95479 |
| Base.en, joint windows | 9.74% | Lexical | 68/73 | 71/73 | 0.94795 |
| Base.en, joint windows | 9.74% | Dense | 69/73 | 73/73 | 0.96621 |
| Base.en, joint windows | 9.74% | Hybrid | 69/73 | 73/73 | 0.96621 |

With Tiny, joint context reduced transcript errors from 162 to 137. Hybrid top-1 stayed the same and top-5 lost one source. This regression illustrates why recognition and retrieval need separate measures. Switching to the [English-only Base.en checkpoint](https://huggingface.co/Systran/faster-whisper-base.en) yielded 112 errors and recovered the top-5 miss. Dense and hybrid tied on the reported metrics. This is known-phrase lookup on a small development sample used during iteration. Results do not establish performance on spontaneous conversation, multilingual recordings, nonspeech audio or general knowledge questions.

## Word timing at a cut

When a recognition segment spans two windows, OmniMind checks that joining the recognized words reconstructs the complete sentence and that their times preserve the order. If either check fails, the complete utterance stays available with coarse timing and an empty word list. An utterance can extend beyond its containing evidence window. The [timed quote search](moment-quotes.md) intersects playback with the selected window and reports clipping.

To refresh an earlier library, ingest the original audio and video again with ASR enabled or rescan the synchronized folder. The new alignment policy publishes an updated revision once. Text and image records keep their extraction profiles. Existing citations still identify the old revision.

### 跨片段转写

一句话跨过切分点时，系统会核对逐词文字和时间顺序。词表丢字或顺序异常时保留整句和粗略时间，不再标注逐词起止时间。整句的时间可能跨越当前片段，播放请取二者的交集。启用 ASR 后重新导入音视频，或重新同步资料夹，即可应用新校验规则。已有引用仍然指向此前的修订。
