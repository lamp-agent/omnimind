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

## Independent comparison on the remaining 895 questions

The [full aggregate report](../benchmarks/results/mosaic-links-full.json) excludes both pilot personas. It covers all **68 remaining personas**, **760 answerable questions** and **135 unanswerable questions** in the [frozen split](mosaic.md). This comparison uses the original attachments. It measures which sources an application can open, without running a reader or the official answer judge.

Use the [verified full native release](mosaic-media.md) with separate pilot and full directories. The following command checks the entire release offline, including all 923 question IDs and the original files, then evaluates the frozen 895. The content hash in the report therefore covers the full download. The split hash identifies the evaluated subset. No network access or GPU is needed.

```sh
python -m benchmarks.mosaic_links_full --root work/mosaic-full --workers 1
python -m pytest -q tests/test_mosaic_links_full.py
```

The default is one process. Up to four workers can handle independent personas. Every question gets a fresh catalog used for both comparisons. The same five seeds are reused with and without links, with one lookup per seed and up to five additional distinct chunks. The runner rechecks the seed order after binding. Timings are sums of operation durations and will vary by machine. With parallel workers their sum can exceed wall time.

### Handling missing attachment labels

The raw data contain 10,451 attachments across 15,691 session occurrences. Of those, 189 attachments in 14 questions lack the `_tier` field used in the pilot. We report three views of one run.

| Report field | Answerable | Unanswerable | Attachments | Required |
| --- | ---: | ---: | ---: | ---: |
| `all_895` | 760 | 135 | 10,451 | 1,539 |
| `explicit_tiers_only` | 748 | 133 | 10,262 | 1,513 |
| `missing_tier_subset` | 12 | 2 | 189 | 26 |

The last two rows are disjoint and sum to the first. For an absent tier, the runner requires agreement between the message's `has_answer` flag and whether its fact key occurs among `required_for_answer` facts. If both indicate a requirement, it counts the attachment as required. Disagreement aborts scoring. Explicit tiers are preserved and checked by the pilot scorer. The input transcripts and media locations were checked for equality before and after this scoring convention. Supplemental labels are never written to the release or encoded into the index.

### Results under the fixed expansion budget

| Measure | Evidence seeds | Document seeds |
| --- | ---: | ---: |
| Required attachments found by search alone | 0 / 1,539 | 0 / 1,539 |
| Required attachments after unbound expansion | 0 / 1,539 | 0 / 1,539 |
| Required attachments after linked expansion | 1,294 / 1,539 (84.08%) | 1,180 / 1,539 (76.67%) |
| Required attachment recall averaged by question | 86.68% | 79.46% |
| At least one required attachment | 747 / 760 | 729 / 760 |
| All required attachments | 542 / 760 | 450 / 760 |
| Visible attachments in gold sessions | 2,292 / 2,498 | 1,472 / 1,965 |
| Questions with all gold sessions, unbound → linked | 629 → 615 | 723 → 721 |
| Unanswerable questions reaching media after linking | 132 / 135 | 131 / 135 |

| Required attachments found after linking | Evidence seeds | Document seeds |
| --- | ---: | ---: |
| Explicit tiers only | 1,273 / 1,513 (84.14%) | 1,157 / 1,513 (76.47%) |
| Missing-tier subset | 21 / 26 | 23 / 26 |
| All images | 811 / 883 | 734 / 883 |
| All audio clips | 319 / 470 | 292 / 470 |
| All videos | 164 / 186 | 154 / 186 |

The distinction between finding a session and finding its required files also appears in the larger split. With ordinary evidence seeds, 91.75% of visible attachments belonged to a gold session, while 51.80% were actually required. Document grouping reached more complete sets of gold sessions but exposed fewer required attachments.

**The fixed budget can displace useful evidence.** Ordinary unbound expansion returned 7,147 chunks including seeds across the 760 answerable questions. Linked expansion returned 7,592 and displaced 2,330 earlier chunks. Fourteen questions lost complete gold-session coverage. Both document-grouped runs returned 7,600 chunks, and two questions lost complete gold-session coverage. A reader must still check relevance, especially because the linked strategies returned media for most unanswerable questions.

All 21,229 original media windows passed the source-location check across 33,265 bidirectional links. Some messages span multiple text chunks and some attachments have multiple windows. The experiment ran in about 23 minutes with at most four concurrent CPU workers and no GPU. These counts and timing describe this input, implementation and machine.
