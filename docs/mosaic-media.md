# MOSAIC original-media verification

This companion to the [MOSAIC offline evaluation](mosaic.md) prepares the files used by `--representation native`. It follows the [publisher's dataset layout](https://huggingface.co/datasets/gzone0111/MOSAIC) at revision `c4567178d7430d87484db1ab207f5c8aaa26199a`. The [authors' code](https://github.com/HKUST-KnowComp/MOSAIC) and [paper](https://arxiv.org/abs/2610.29249) describe the public research task.

**Check permissions before downloading.** The pinned release was publicly readable without authentication. We found no explicit license permitting general use or redistribution. Confirm that the intended research, storage and reporting are allowed. Keep the release, partial files, traces and diagnostic logs private. This repository includes the verifier and aggregate measurements only.

## Inputs

Both scopes use only the filtered question inventories and the original attachments referenced by messages in the question histories. The verifier checks the sorted question IDs as well as the raw file bytes. No generated descriptions, intermediate model outputs or indexes are needed.

| Scope | Personas | Questions | MP3 | PNG | MP4 | Total bytes including annotations |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `pilot` | 2 | 28 | 171 | 118 | 25 | 306,880,221 |
| `all` | 70 | 923 | 5,907 | 4,297 | 561 | 9,309,401,205 |

The pilot contains both previously inspected personas. The full data includes those same questions. The filtered release uses 10,765 distinct media paths with 10,765 distinct file digests. It omits 1,127 other media files present in the repository. The 70 annotation files occupy 122,899,490 bytes. Leave extra space for temporary catalogs, downloads and optional private error analysis.

## Run from an installed checkout

Verification operates offline by default. Point `--root` at a private directory containing `dataset/`. Keep distinct scopes in separate directories. Every selected question must have all of its media. An incomplete release, an extra question inventory or an invalid digest stops verification.

```sh
python -m benchmarks.mosaic_media --root work/mosaic-pilot --decode
python -m benchmarks.mosaic_media --root work/mosaic-full --scope all --decode
```

If you have permission to fetch the data, add `--download`. The following commands fetch and check each scope. Only the one you plan to evaluate is needed.

```sh
python -m benchmarks.mosaic_media --root work/mosaic-pilot --download --decode
python -m benchmarks.mosaic_media --root work/mosaic-full --scope all --download --workers 3 --decode
```

- The client uses anonymous HTTPS GETs to the fixed Hugging Face release and its delivery hosts. It ignores environment proxy settings. It uses two download workers by default and permits one to four. It observes retry delays and the provider's remaining request quota.
- Rerun the same command after an interruption. The downloader verifies completed files, and requests missing byte ranges for partial files. If the server sends a full object instead, the temporary transfer restarts. Completed files are verified before promotion. Incorrect existing files cause an error. Use a fresh root if a cache is corrupt.
- `--decode` runs the same `media.extract` iterator used during ingestion to completion on each verified file. It counts segments, images, sampled frames and waveform windows, rejects non-finite audio and reports zero-valued waveforms separately. Decode failures produce a local error log with the failing relative paths and exception classes, then a nonzero exit. Keep the log private.
- Progress goes to standard error. A successful run emits aggregate JSON to standard output. File verification alone runs no embedding model, ASR, OCR, generated captioner or remote judge.

### Integrity checks

During a download, the [verifier](../benchmarks/mosaic_media.py) validates the selected Git blob inventory, checks annotation bytes, resolves only the `clean_output/media/` path suffixes and validates the corresponding Git LFS SHA-256 inventory against the pinned content digest. Every resulting leaf must be an allowed path under the chosen root. The per-file size cap is 16 MiB.

For both networked and offline runs, compute a lowercase SHA-256 digest for each original file. Pair the relative path, starting with `dataset/` and using forward slashes, with the digest separated by one tab. Sort the resulting strings, join with LF and no trailing newline, encode as UTF-8 and take SHA-256. This covers the filtered annotations and all referenced media. It excludes timestamps, local folder names and auxiliary files.

| Scope | Combined SHA-256 |
| --- | --- |
| Pilot | `2c6c27681c149d1c864ac498cabac1d618fb1fd240a405b9902d276b2468decf` |
| All | `1cd5c44dedcf03c4396dc03738c7ca78b0aa855b691244eeb6d690409f0ea168` |

### Full release decode check

We verified all 70 filtered annotation files and 10,765 media payloads against the pinned release. Using OmniMind 0.2.0, PyAV 19.1.0 and Pillow 13.0.0, we consumed each original attachment through the end of its extraction iterator. All 10,765 completed successfully. The [aggregate results](../benchmarks/results/mosaic-media.json) include both scopes and the development pilot measurements.

| Type | Original files | Extracted segments | With representative image | With audio samples | With nonzero audio |
| --- | ---: | ---: | ---: | ---: | ---: |
| MP3 | 5,907 | 16,261 | 0 | 16,261 | 16,261 |
| PNG | 4,297 | 4,297 | 4,297 | 0 | 0 |
| MP4 | 561 | 1,384 | 1,384 | 893 | 893 |

Separate container inspection found audio streams in 366 of the 561 videos. None contained an embedded subtitle track. The video reader sampled 8,132 frames across the video windows. These counts establish native input coverage. Retrieval and answering still require separate evaluation.

## Evaluate locally

Run the [offline evaluator](mosaic.md) after verification. For the lightweight baseline, use a clean process with the local encoder, no configured model services or enrichment, exact search and the default reader. Each question gets its own temporary catalog. The last command excludes both previously examined personas and verifies the independent 895-question inventory.

```sh
python -m benchmarks.mosaic --root work/mosaic-pilot --representation text --k 5
python -m benchmarks.mosaic --root work/mosaic-pilot --representation native --k 5
python -m benchmarks.mosaic --root work/mosaic-full --representation native --k 5
python -m benchmarks.mosaic --root work/mosaic-full --representation native --unseen --k 5
```

The text run reads the visible session history. The native run also indexes each original attachment. The extractor samples ordered frames, a representative image and any synchronized waveform for each video window. The lightweight encoder combines available features into one search vector. The default reader extracts answer text from passages. A media file can contribute to session-level retrieval without providing a quotation.

### Development results

With OmniMind 0.2.0, `local-v2`, enrichment off and one reader hop, the pilot covered 24 answerable questions and four unanswerable questions. We measured 512 session transcripts, 3,912 text chunks and 314 original attachments. All 314 decoded successfully. The 171 audio files yielded 533 windows with nonzero samples. The 118 images yielded 118 previews. Of 25 videos, 16 had an audio stream and none had an embedded subtitle stream. The 62 video windows produced 62 representative images and 360 sampled frames. Forty windows carried synchronized nonzero audio.

| Input | Session recall@5 | All required sessions@5 | Citation session F1 | Answer alias and full citation | Correct abstention |
| --- | ---: | ---: | ---: | ---: | ---: |
| Text | 94.44% | 20/24 | 41.53% | 1/24 | 3/4 |
| Text and original media | 93.06% | 19/24 | 41.53% | 1/24 | 3/4 |

In the native run all 140 top-five slots and all 39 citations contained text chunks. Session recall changed on one question. Ingestion and decoding alone therefore establish little about usable audiovisual evidence. The two-persona pilot is a development diagnostic. It carries no official MOSAIC score.

Every attachment in this pilot accompanied a nonempty message. Of the 213 sessions containing attachments, 68 had more than one. The baseline adapter stores transcripts and attachments as separate documents with opaque source names. It retains session and message coordinates in the evaluator for scoring. An attachment hit does not automatically deliver the associated message or sibling media to the reader. This limits conclusions about how the system handles references such as “the second clip”.

## 中文说明

先核实原始数据的使用许可。脚本默认离线校验，只有显式指定 `--download` 才访问固定的公开数据源。选择 `pilot` 可验证 28 道已见开发题，选择 `all` 则覆盖 923 道题。添加 `--decode` 会逐个读完原始音频、图片和视频，并在出现解码错误时写入本地诊断记录。

完整集的 10,765 份原始媒体均通过校验并成功解码。561 段视频中有 366 段包含音轨，共采样 8,132 帧。开发样本包含 314 份媒体。轻量模型的前五条检索结果和回答引用仍全部来自文字。会话与附件的对应关系主要用于事后评分，检索到某份附件时，阅读器不会自动得到该条消息的正文。应分别看待文件可解码、证据能被检索和答案得到证据支持这三件事。
