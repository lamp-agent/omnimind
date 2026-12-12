# Media ingestion and evidence anchors

OmniMind reads local files through `omnimind.media.extract`. This stage preserves visible text, decoded waveforms, sampled frames and source locations. OCR, speech transcription, descriptions and learned embedding models are separate stages. A successful decode alone makes no claim about semantic accuracy.

```python
from contextlib import closing
from pathlib import Path
from omnimind.media import Limits, extract

with closing(extract(Path("lecture.mp4"), limits=Limits(seconds=7200))) as parts:
    for part in parts:
        print(part.modality, part.start, part.end, part.page, part.meta.get("frame_time"))
```

Consume the iterator to completion before committing an asset. A late parse or budget error raises `MediaError` (a `ValueError`). Closing a partially consumed iterator releases its readers. The core stages partial results before publication.

## Formats and anchors

| Source | Indexed units | Evidence location |
| --- | --- | --- |
| Plain text, Markdown, logs, code, delimited and structured text | Unicode chunks with paragraph and sentence boundaries | Half-open `char_start` and `char_end` in the decoded text |
| HTML | Static text, including image alt text. No JavaScript execution or fetching | Character offsets in the extracted text |
| PDF | Rendered page and native text layer together. Scans retain the page image without invented text | One-based page number, offsets within that page's extracted text |
| DOCX | Body paragraphs, table text, embedded raster pictures | One-based first body block for each group |
| PPTX | Slide text, grouped shapes, tables and embedded pictures | One-based slide number |
| XLSX | Cached cell values from visible worksheets, tab-separated | Sheet title, inclusive one-based row interval |
| JPEG, PNG, WebP, BMP, GIF, TIFF, AVIF | EXIF-oriented JPEG preview, white background for transparent pixels | One image, or one page per TIFF frame |
| SRT and WebVTT | Individual subtitle cues | Seconds from the beginning of the source |
| WAV, FLAC, MP3, Ogg, Opus, AAC, M4A, WMA | 16 kHz mono float32 samples | Half-open `[start, end)` in seconds |
| MP4, MOV, M4V, MKV, WebM, AVI, MPEG, WMV and FLV | Ordered frames, one representative image, synchronized audio if present and supported timed subtitles | Interval, `frame_time` and `frame_times` in seconds |

Use `sorted(omnimind.media.SUPPORTED_EXTENSIONS)` for the exact suffix list. Decoders depend on the installed Pillow and PyAV builds. AVIF requires a Pillow build with AVIF support. Source filenames are kept outside the extracted text.

## Time alignment

**Video.** The reader derives a common origin from container timestamps. It examines downscaled frames at approximately 6 Hz, compares color distributions and pixel changes, and detects hard cuts at least 250 ms apart. Long shots are divided near four-second boundaries. Actual boundaries follow frame presentation times. The highest-detail sample represents each shot. Up to eight smaller frames, sampled near 2 Hz in presentation order, remain available to encoders that consume videos. Short flashes, rapid edits and fades can escape detection.

Audio samples use the same media clock. The reader preserves positive track offsets, fills short gaps inside covered video intervals with silence, and leaves `audio=None` when a shot has no matching samples. The first audio stream and first video stream are used. Alternate angles and language tracks require separate imports. Video segments cover the video timeline only.

For timed subtitles, the first supported text track is joined with all intersecting segments. A cue that spans two shots appears in both with its original interval under `meta["subtitles"]`. Supported packet types include SubRip, WebVTT, MP4 timed text and ASS/SSA. Bitmap captions and cues lacking duration are skipped. Sidecar files are only read when imported separately.

**Audio.** Independent sound recordings are segmented at sustained pauses or strong changes in stable spectral content. A 50 ms analysis hop and a one-second lookahead keep boundaries near acoustic changes. Otherwise, adjacent eight-second windows share half a second. `meta["cut"]` records the reason. The detector is a signal-processing heuristic and does not identify speakers. Use `audio_clip(path, start, end)` for a mono preview up to 30 seconds. Preview seeking depends on the container's seek support.

## Reader limits and fidelity

- `Limits` defaults to 4 GiB per file, 16 MiB for raw text, 24 million extracted characters, 20,000 segments, 2,000 pages, 48 megapixels per raster, six hours, and two million decoded frames per track. HTTP and storage limits can be lower. The longest edge of a preview is 1,280 pixels.
- Text readers accept UTF-8, UTF-16 with BOM and a GB18030 fallback. Ordinary chunks contain up to 1,000 characters with 120 characters of overlap. PDF passages use up to 1,800 characters and share their original page preview.
- ZIP-based Office readers check compressed and aggregate uncompressed sizes (128 MiB), member count (5,000) and encryption before parsing. XLSX reads cached values without calculating formulas. Legacy Office binaries, macros, charts, speaker notes and Word pagination are outside this reader's coverage. GIF and animated WebP use the first frame.
- PDFium calls are serialized in this process. Rendered pages preserve visual layout even when native text extraction has a poor reading order. Scanned pages need OCR for lexical search.
- Treat uploaded data as untrusted. These reader budgets limit normal extraction work and cannot strictly bound memory or CPU inside native decoders. Isolate parsing in resource-limited workers for public deployments.

## 中文速览

文本保留字符偏移，PDF 保留页码、原始文字层和页面图像，Office 表格保留工作表名称与行号。扫描文档、纯图片和无字幕音视频需要额外的 OCR、语音识别或原生多模态模型才能按内容做语义检索。视频按镜头分段，保存同步音轨、代表帧、顺序采样帧与字幕时间。音频优先在持续停顿或稳定声源突变处切分。所有时间以原文件起点为基准，单位为秒，区间含起点、不含终点。测试通过本地生成的真实编码文件验证时间轴、跨镜头字幕、音轨延迟、PDF 并发读取与资源限制。

Run `python -m pytest -q tests/test_media.py` with the development extras installed. Fixtures are generated locally using PyAV, Pillow, ReportLab and Office libraries. No sample downloads or system FFmpeg executable are required.
