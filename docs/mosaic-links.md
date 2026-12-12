# Finding original MOSAIC attachments from conversation text

On 24 answerable pilot questions, following explicit links from five ordinary search hits exposed **43 of 53 required attachments**. The same expansion without links exposed none. The links displaced some useful text, and **all four unanswerable questions also returned media**. An accessible file alone cannot justify an answer.

This is a retrieval diagnostic on two previously examined personas. It measures whether a reader could open an attachment associated with a matching message. It does not test interpretation of images, audio or video, produce an answer, judge refusal quality or establish a leaderboard score. See the [aggregate run](../benchmarks/results/mosaic-links.json) for raw counts.

## Reproduce

Use an authorized local copy of the [pinned native pilot](mosaic-media.md) in a directory containing `dataset/`. The runner checks the annotation and media inventory, question IDs and file digests before indexing. It makes no downloads or model API calls. Run from the repository root in a clean environment with the default local encoder, exact search, no OCR, no transcripts, no captions and no reranker.

```sh
python -m benchmarks.mosaic_links --root work/mosaic-pilot
python -m pytest -q tests/test_mosaic_links.py
```

The 28 questions cover 512 session occurrences and 314 original attachments. Each question gets a private temporary catalog. The transcript reproduces the [native benchmark](mosaic.md) with explicit Windows CRLF line endings. It includes the timestamp, speaker and displayed message. The index uses neutral titles and ordinal source names. Questions, upstream filenames, plans, generation prompts, answer flags and requiredness labels do not determine the links.

## Source locations and checks

While serializing a session, the runner records a half-open range of Unicode code points for each message body. Speaker labels lie outside the range. This preserves the position of later identical messages. It intersects the recorded span with each text chunk's original offsets and checks the stored text against the source. Every nonblank intersection is linked to every window of that message's attachment. It never claims a particular word aligns with a particular instant in a recording.

Of the 314 attachment messages, 132 intersected multiple overlapping chunks. A total of 166 attachments produced multiple media windows. The 1,214 resulting links passed a bidirectional check. The verifier also reopened all 713 evidence records, checked that their original files existed and validated the time bounds for audio and video. This establishes working source locators within the lifetime of each temporary catalog. The report contains no per-question records, transcripts or media.

## Fixed expansion budget

1. Search with the released question and retain the top five seeds. Run both ordinary evidence search and `group_by="document"`. Each session transcript and attachment is a separate document.
2. Call `related` once per seed with a limit of five. Read the five result lists in round-robin order, skip repeated evidence IDs including seeds and add up to five new chunks in total. This is the unbound comparison.
3. Install the source links, repeat that one-hop expansion on the identical seeds, then verify that the original search ranking has not changed. Direct links have priority. No gold labels filter or reorder expansion results.

The two paths share the same maximum cost in calls and returned chunks. They can fill different numbers of slots. On the 24 answerable questions, ordinary unbound expansion returned 226 chunks including seeds, compared with 240 after binding. Document-grouped expansion returned 240 in both cases.

## Attachment and session labels

Scoring runs after both retrieval paths. It uses the pilot's `_tier=required` attachment markers, checking each against the enclosing message's `has_answer` flag and membership in the plan's `required_for_answer` facts. All 53 required occurrences belonged to a labeled answer session. The separate `is_required` field is absent on some attachments. The pilot supplies no gold time range for a specific answer within a recording.

A single returned window makes its attachment visible. Multiple windows of the same session and message count only once. The gold-session share counts distinct visible attachments in any `answer_session_ids` session, divided by all visible attachments. The required share uses the stricter attachment labels. Seeing all gold sessions does not guarantee seeing the required files.

| Results for 24 answerable questions | Evidence search | Evidence + unbound | Evidence + links | Document search | Document + unbound | Document + links |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Distinct visible attachments | 0 | 0 | 77 | 0 | 0 | 61 |
| Of those, in gold sessions | 0 | 0 | 72 | 0 | 0 | 50 |
| Required attachments found, out of 53 | 0 | 0 | 43 | 0 | 0 | 37 |
| Questions reaching at least one required attachment | 0 | 0 | 24 | 0 | 0 | 22 |
| Questions reaching all required attachments | 0 | 0 | 15 | 0 | 0 | 13 |
| Questions covering all gold sessions | 19 | 20 | 19 | 22 | 23 | 22 |

Ordinary linked expansion reached 23 of 28 required images, 12 of 16 audio clips and 8 of 9 videos. Its overall attachment recall was 81.1% (43/53). Giving each question equal weight yielded 82.6%. Among the 77 visible files, 93.5% were in gold sessions but only 55.8% were required. Document grouping covered more complete sets of gold sessions but reached fewer required files.

The fixed cap imposed a tradeoff. Explicit links displaced 71 chunks from the ordinary unbound result sets and 61 from the document-grouped sets. Both modes lost one previously covered gold session. Neither lost a required attachment because unbound expansion had retrieved none. For the four unanswerable questions the linked strategies exposed nine and eight attachments respectively. All four questions in either mode reached at least one attachment. A reader still needs to verify actual support and decline unsupported questions.

## Measured cost

One local run with process affinity restricted to two logical CPUs and one BLAS thread took about 102 seconds. Ingest and source-range mapping took 77.78 seconds, installing the links took 7.66 seconds, and verification took 10.46 seconds. Across 56 question and seed-mode combinations, unbound expansion took 0.90 seconds and linked expansion took 0.92 seconds. The latter always ran second on the same catalog. These single-run timings include cache and ordering effects.
