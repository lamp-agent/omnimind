# What an attachment budget buys on MOSAIC

The document-wide policy found **1,452 of 1,539 required attachments (94.35%)** on 760 answerable questions. The original linked evidence search found **1,294 (84.08%)**. All required files appeared for 677 questions, compared with 542. The broader lookup surfaced 3,632 files instead of 2,498 on answerable questions. The share of these files marked as required fell from 51.80% to 39.98%. All 135 unanswerable questions also surfaced media.

These figures measure whether a reader can **open the original attachment**. A hit counts even when the first returned audio or video segment omits the fact in question. The benchmark measures neither interpretation nor question answering. Assessing whether a reader can abstain correctly requires a separate test. This is an unofficial diagnostic on a public split already used for [linked retrieval](mosaic-links.md). The [aggregate record](../benchmarks/results/attachment-ranking.json) contains no original messages or media.

## How ranking works

All methods search one private catalog per question. The local encoder, exact retrieval, CRLF session text, attachment windows and explicit message-to-media bindings match the earlier [native link evaluation](mosaic-links.md). Each message is linked by its actual nonblank intersections with transcript chunks. Neutral titles and ordinal source keys keep filenames out of the search fields. The query supplies only the released question. The index uses the visible session text and original files. It receives no model-generated descriptions, answer flags, evidence plans or requiredness labels.

Each policy returns at most five seeds and five extra results. It can request one page of up to five candidates per seed. Round-robin selection visits the first item of each page in seed order, then the second of each page and so on. The limit is on **returned evidence**. The internal work differs. Grouped retrieval considers a larger initial pool than ordinary evidence search, and a document-wide lookup can scan more links than a chunk-local lookup. A media hit with a quote can also use more reader tokens than a plain text hit.

* **Evidence** and **document** call `related` on the individual seed chunks, with evidence-level and document-grouped search respectively. The latter keeps one seed per document. Both skip duplicate evidence IDs.
* **Distinct** reuses the exact same seeds and neighbor pages as its corresponding baseline. It favors unseen documents first, then fills remaining slots with unused chunks from previously seen documents.
* **Source** calls `search_with_attachments`. Each grouped seed may contribute explicitly bound media from any text chunk of the same current revision. The lookup respects the principal's collection access. Each linked media document contributes one segment, ordered by the earliest anchor's chunk position and character offsets. The selected binding records its own text evidence ID, which may differ from the search hit. The final list omits documents already represented. All 4,475 grouped seeds here were text.
* **Nearest**, **reverse** and **content** vary the document-wide order. Nearest starts with the shortest chunk distance from the seed and selects a representative there. Reverse sorts each file's earliest anchor in descending source order. Content sorts by file digest. All 10,765 files in this release have distinct digests, so this control is deterministic for the measured population and independent of message order. These comparisons keep grouped seeds and output limits fixed.

The runner reopens every distinct text–media pair returned by the four document-wide policies per question, confirms that the catalog copy exists and compares its quote and position with stored evidence. It verified 6,292 pairs across the split. The earlier link audit covered all 21,229 windows and 33,265 explicit edges.

## Order sensitivity and controls

We selected source order after trying policies on the two pilot personas. In 24 answerable pilot questions, the earlier evidence method exposed 43/53 required files. Prioritizing distinct documents over the identical pages exposed 45/53. Document-wide source order exposed 52/53, nearest order 44/53, digest order 39/53 and reverse source order 27/53. These numbers informed design and stay outside the larger comparison.

Changing import order checks a different issue. On the 28 pilot questions we reimported the actual media in reverse order, leaving the transcript and message coordinates intact. We compared source session, message occurrence, media position, text chunk position and anchor start in result order. All four document-wide orderings reproduced the same lists on 28/28 questions. The evidence and evidence-distinct policies retained their ordering on 16/28 questions each. Document and document-distinct did so on 19/28 each. This check addresses accidental ingestion-order dependence. **The release may still place required attachments unusually early.** Treat the gap between forward and reverse source order as a warning when transferring results to other collections.

The larger comparison includes 68 other personas. The earlier release had already reported aggregate scores on them. We froze the eight policies before this comparison and checked both old linked baselines per question. The public runner calls the product API for the main policy. The original measurement used an isolated copy of the [0.4.0 engine](https://github.com/lamp-agent/omnimind/tree/8d2409a13eb1c2cb8ca460aed3614420bba87fcd) with the same primary source ordering and round-robin selection. The product adds a source-key tie-breaker after the file digest and excludes already returned media before taking each candidate page. The measurements predate the partial vector cache. We checked the frozen implementation against the product API on all 28 pilot questions. We also checked it against the [0.5.0 API](https://github.com/lamp-agent/omnimind/tree/97184700a7c1866f2faa40533a1e435b0646e77e) on the first four questions from the larger run. We have not rerun all 895 questions after adding page retrieval and updating the vector cache. The run used 784 disposable disk catalogs and 111 isolated in-memory SQLite catalogs. Before assigning questions to the in-memory backend, we compared every score and source-check count for the same four questions. Each question has one final result. Product handling of media already present in the seeds does not affect this split because none occurred.

| Policy | Required files | Recall | All required | Complete sessions | Both | Negative media |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Evidence | 1,294 | 84.08% | 542 | 615 | 513 | 132 |
| Evidence, distinct | 1,309 | 85.06% | 556 | 622 | 528 | 132 |
| Document | 1,180 | 76.67% | 450 | 721 | 442 | 131 |
| Document, distinct | 1,209 | 78.56% | 477 | 723 | 469 | 131 |
| Source | 1,452 | 94.35% | 677 | 720 | 665 | 135 |
| Nearest | 1,353 | 87.91% | 596 | 720 | 586 | 135 |
| Reverse | 845 | 54.91% | 318 | 720 | 313 | 135 |
| Content | 1,145 | 74.40% | 461 | 720 | 455 | 135 |

“Complete sessions” means at least one result from every gold session. “Both” additionally requires every required attachment. “Negative media” counts unanswerable questions with any returned media. Required attachment recall uses total files across all questions. Repeated windows of the same attachment occurrence count once. File counts and question counts therefore have different denominators.

| Policy | Image / 883 | Audio / 470 | Video / 186 | Visible files on answerable questions | Required share | Visible files on negatives |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Evidence | 811 | 319 | 164 | 2,498 | 51.80% | 310 |
| Evidence, distinct | 826 | 319 | 164 | 2,714 | 48.23% | 324 |
| Document | 734 | 292 | 154 | 1,965 | 60.05% | 308 |
| Document, distinct | 758 | 296 | 155 | 2,323 | 52.04% | 329 |
| Source | 856 | 420 | 176 | 3,632 | 39.98% | 571 |
| Nearest | 813 | 372 | 168 | 3,632 | 37.25% | 571 |
| Reverse | 538 | 228 | 79 | 3,632 | 23.27% | 571 |
| Content | 684 | 329 | 132 | 3,632 | 31.53% | 571 |

The 14 questions missing explicit attachment tiers are reported separately. The runner accepts a missing tier only if the message answer flag agrees with the required fact list. Every explicit tier must also agree. See the [label policy](mosaic-links.md#handling-missing-attachment-labels). On explicit tiers alone, source order found 1,429/1,513 files compared with 1,273 for ordinary evidence search. On the other 14 questions the counts were 23/26 and 21/26.

Source and nearest returned equal numbers of media files (3,632 for positives and 571 for negatives). Source exposed 99 more required files, a 6.43 percentage point difference. The larger 10.27 point gain against evidence also reflects grouping and expansion across the full document.

Audio accounted for 101 of the 158 additional required files. Source order reached every gold session on 720 questions. The document-grouped distinct control reached 723, but only 469 of those also had all their required files, compared with 665 for source order. When exposing attachments to a reader, keep their message anchors visible and check whether the content supports the answer.

## Paired differences

| Source minus linked evidence | Change in percentage points | 95% interval | Improved questions | Regressed questions |
| --- | ---: | ---: | ---: | ---: |
| Required file recall | 10.27 | 8.24 to 12.36 | 163 | 24 |
| All required | 17.76 | 14.21 to 21.29 | 158 | 23 |
| Complete sessions | 13.82 | 11.31 to 16.49 | 106 | 1 |
| Both | 20.00 | 16.19 to 23.88 | 175 | 23 |

Each draw samples 68 personas with replacement and includes all questions of every selected persona in both arms. Ratios are recomputed from pooled counts. Intervals use the 2.5th and 97.5th percentiles of 10,000 draws with NumPy seed 20261213. The JSON also records improved and regressed questions against each control. The intervals describe variation across these personas. They do not account for pilot selection, multiple comparisons, construction bias or changes in the distribution of source material.

## Reproduce

Follow the [native media instructions](mosaic-media.md) to prepare the full pinned release locally. Use a clean checkout with the default local encoder and no enrichment. The runner checks file fingerprints and the inventory, opens one short-lived index per question, and emits aggregate JSON to stdout. It performs no downloads. Set `--workers` from 1 to 4 according to available memory and storage throughput.

```sh
python -m benchmarks.attachment_ranking --root work/mosaic-full --workers 1
python -m benchmarks.attachment_ranking --root work/mosaic-pilot --pilot-order-check
python -m pytest -q tests/test_attachment_ranking.py
```
