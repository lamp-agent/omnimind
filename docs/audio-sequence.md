# Can retrieval distinguish the same sounds in reverse order?

This is a controlled stress test of `KnowledgeBase.sequence(first, then)`. Each target recording competes against a recording with the very same two waveforms in the opposite order. The full search space is 50 recordings. The caller supplies two separate event descriptions in the requested order. Parsing a free-form sentence into events is outside this test.

## First run

**88 of 100 searches found the right file first with both event windows grounded.** The pair-level 95% bootstrap interval was 80% to 95%. File-only retrieval succeeded 99 times. On 11 searches at least one window covered too little of its assigned interval despite a correct file match. The remaining search returned a different event pair first. No search ranked the reversed file first.

| Panel | Grounded@1 | File Hit@1 | File Hit@5 | Both directions grounded | Both directions correct file |
| --- | ---: | ---: | ---: | ---: | ---: |
| English | 45/50 | 49/50 | 50/50 | 20/25 | 24/25 |
| Chinese | 43/50 | 50/50 | 50/50 | 18/25 | 25/25 |

Across both languages and both directions, **17 of 25 pairs** passed all four grounding checks. The [aggregate report](../benchmarks/results/audio-sequence.json) records 168 indexed windows, including 126 with sound vectors and zero spanning both events. An independent catalog check found that each file had a sound window capable of covering at least half of each respective interval. The single recording per category, long artificial pauses and absence of simultaneous events limit how well these results predict performance on unedited audio.

## Construction

We used [Karol J. Piczak's ESC-50](https://github.com/karolpiczak/ESC-50/tree/33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6), described in [ESC: Dataset for Environmental Sound Classification](https://doi.org/10.1145/2733373.2806390). The [dataset terms](https://github.com/karolpiczak/ESC-50/blob/33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6/README.md#license) specify [CC BY-NC 3.0](https://creativecommons.org/licenses/by-nc/3.0/) for the full collection. We combined recordings with digital silence for local noncommercial evaluation. Keep the [original per-recording attribution](https://github.com/karolpiczak/ESC-50/blob/33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6/LICENSE) with the source data. The repository provides code and aggregate measurements only.

1. Use fold 1. Its recordings were outside the earlier text-to-audio index and had previously served as audio queries. The [English and Chinese event descriptions](audio-evaluation.md) and classes were already known. This is a new arrangement of familiar materials.
2. Prefix each filename and category name with `sequence-v1/` before hashing with SHA-256. For each class take the filename with the smallest hash among its eight fold-1 recordings. Sort the 50 categories by their hashes and pair adjacent entries. No listening, score filtering or example replacement enters the selection.
3. Make two files per pair, A followed by B and B followed by A. Preserve the complete five-second 44.1 kHz mono 16-bit PCM source bytes. Insert 11 seconds of zero PCM between them. The original sounds occupy [0, 5] and [16, 21] seconds in either file. Index in order of the SHA-256 of each composite PCM stream, with this digest as the basename. Titles carry no event or direction labels.
4. The gap exceeds the eight-second window cap and separates the two events even on the fixed 7.5-second stride. Adaptive boundaries may split a sound further. We check actual indexed windows for cross-event overlap. This spacing makes localization easier than a crowded recording.
5. Search the whole collection for each direction in both languages. The 25 pairs yield 100 searches. The frozen corpus and prompt fingerprint is `34c23bb40ea471d50eafef412169b8ed992c70baf7eb7c27307bc81a34d134a7`.

## Scoring

Use the production sequence call with `limit=5` and `max_gap=20` seconds. Each event search retrieves up to 100 windows. The sequence path considers distinct nonoverlapping windows in a single document, checks reverse evidence where available and ranks documents by the geometric mean of the two event scores. This evaluates the complete retrieval path, including any losses from the single-event candidate limits.

**Grounded@1** requires the right file at rank one and two ordered windows, each overlapping the assigned five-second source interval for at least 2.5 seconds. The labels are insertion intervals. They do not mark the audible onset or duration of the actual sound within a source file. We also count file-only Hit@1 and Hit@5, a reversed file at rank one and success on both directions of a pair. An order-invariant system returning the same ranked list for A→B and B→A can get at most 50% Hit@1 and zero pairs correct in both directions.

For the primary interval, average all four grounded outcomes per pair and bootstrap 25 pairs with replacement, 10,000 times with seed 42. Report the 2.5th and 97.5th percentiles. The interval describes variation across these pairs. It cannot account for alternative recordings, alternative pairing schemes or pretraining overlap.

## Reproduce

Follow the local [CLAP](clap.md) and [Chinese translation](translation.md) installation guides. The [runner](../benchmarks/audio_sequence.py) uses a fresh temporary library and deletes it with all composite recordings on exit. It provides no per-recording output option. The fingerprint check works without the optional models.

```sh
python -m benchmarks.audio_sequence --data /path/to/ESC-50 --check-only
export OMNIMIND_ENCODER=local OMNIMIND_AUDIO_MODE=clap
export OMNIMIND_CLAP_PATH=/path/to/clap-htsat-unfused OMNIMIND_CLAP_DEVICE=cpu
export OMNIMIND_TRANSLATION_PATH=/path/to/opus-mt-zh-en
unset OMNIMIND_ASR_MODEL OMNIMIND_RERANK_MODEL
python -m benchmarks.audio_sequence --data /path/to/ESC-50 --output work/sequence.json
```

The measured run used CLAP FP32 for acoustic scores and OPUS-MT for Chinese input. The local encoder populated the standard index without contributing to CLAP-only scores. We ran on CPU with Python 3.12.10, torch 2.15.0+cpu, Transformers 5.27.1, ONNX Runtime 1.32.0, SentencePiece 0.2.1, four OpenMP and MKL threads, one OpenBLAS thread and a maximum CLAP batch size of four.
