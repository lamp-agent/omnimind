# How much MOSAIC evidence reaches the reader?

On the frozen set of 760 answerable questions, the upstream caption representation contains a reference answer or accepted alias in **436** histories. A matching span appears in **371** of the reader's twelve-chunk candidate pools. The local reader abstains in **221** of those cases. Only **10** responses contain a matching span and cite all required sessions.

This diagnostic tracks the availability of text for literal extraction. A passage can mention an answer without supporting it. A correct answer may require a paraphrase, arithmetic or combining several earlier statements, even when no reference string appears anywhere. The counts below do not establish official QA accuracy or cap the performance of a reasoning model.

## Reproduce locally

Follow the [MOSAIC preparation and rights notes](mosaic.md) for the pinned release. Only the three JSON directories are needed. This runner excludes both previously examined personas and verifies the fixed 895-question inventory before scoring. The same 760 answerable and 135 unanswerable questions are repeated across the three inputs. The released code reads local files and prints a single aggregate JSON object. No remote model, per-question trace or original media is needed. Results are diagnostic on an already evaluated split.

```sh
python -m benchmarks.mosaic_coverage --root work/mosaic-full --workers 4 --documents
python -m pytest -q tests/test_mosaic_coverage.py
```

The `--documents` switch also evaluates the new document-grouped search endpoint. Omit it when using the original v0.2.0 engine. Use a fresh environment with the default extractive reader, local-v2 encoder, exact hybrid search, a single answer hop and no reranking. The in-memory index uses the same conversation title, text chunker, embeddings, sparse search, ranking and answer methods as the [v0.2.0 engine](https://github.com/lamp-agent/omnimind/tree/d078b7526ab940580d24fda0475041cbf0963a4b). It reproduces the original Windows CRLF serialization on every platform. Each question gets a separate index, and each conversation session gets a separate document. This shortcut skips persistent file copies and version management. It measures evidence availability, so it should not be used for production ingest timing.

## What a match means

For each question, the runner compares the reference answer and each alias against a single session, chunk or response at a time. It uses NFKC normalization, Unicode case folding, whitespace collapsing and non-word boundaries at both ends of the span. It removes generated numeric citation markers from the response. A row counts at most once per question. A match in **any** gold session differs from a response citing **every** gold session. The latter requirement matters because **587 of 760** answerable questions have multiple labeled sessions.

- **Text** includes session timestamps, roles and visible messages. Each question sees only its own history.
- **Caption** and **omni** additionally include the corresponding upstream textualization for each attachment. These are released text inputs. Neither measures the system's handling of original audio, video or images. A [separate data audit](mosaic.md) found nine exact copies of generation prompts in the omni strings.
- The [upstream text helper](https://github.com/HKUST-KnowComp/MOSAIC/blob/9d3efe84290b0b7869cac653cdb5bc35e10b7d78/evaluation/_common.py#L155-L181) substitutes attachment text for the displayed message. This diagnostic preserves the v0.2.0 convention of retaining both fields. The input choices and metrics differ from an official leaderboard submission.

## Retrieval coverage

All entries in this table are counts out of 760, except rows explicitly labeled as means or medians. Only the top-12 row is the actual reader input. Other rows are independent retrieval diagnostics. The [aggregate report](../benchmarks/results/mosaic-coverage.json) also records the corresponding counts among false abstentions.

| Literal evidence or retrieval property | Text | Caption | Omni |
| --- | ---: | ---: | ---: |
| Anywhere in the question's history | 152 | 436 | 418 |
| In any gold session | 131 | 430 | 412 |
| In the top five chunks | 99 | 287 | 268 |
| In the complete sessions behind those five chunks | 125 | 405 | 393 |
| Distinct sessions among five chunks, mean | 2.82 | 2.38 | 2.32 |
| At least one repeated session among five chunks | 752 | 755 | 756 |
| In the top twelve reader chunks | 134 | 371 | 345 |
| In the first five distinct sessions, expanded search | 144 | 432 | 415 |
| Rank needed for the fifth distinct session, median | 10 | 13 | 14 |
| Every gold session represented in the five chunks | 619 | 571 | 541 |
| Every gold session in the five distinct sessions | 723 | 720 | 723 |

Extending a chunk to its parent session or searching until five distinct sessions are present increases the amount of text examined. These rows reveal where relevant strings survived. They do not imply an answer-quality gain at a fixed token budget. The expanded diagnostic requests up to 60 hits and keeps the first occurrence of each session until five appear. It has a larger candidate pool than the five-chunk search.

### Document grouping

The additional retrieval call uses `kb.search(..., limit=5, group_by="document")`. It asks for one representative chunk per distinct source. It does not change the reader input. The standard search, expanded scan and document grouping use different candidate-pool sizes, so document membership and representative chunks can differ even with identical scores for the candidates they share.

| Measure out of 760 answerable questions | Text | Caption | Omni |
| --- | ---: | ---: | ---: |
| Alias in five ordinary chunks | 99 | 287 | 268 |
| Alias in the five chunks chosen by the expanded scan | 100 | 191 | 159 |
| Alias in the five document-grouped chunks | 100 | 191 | 159 |
| Alias in those documents' complete sessions | 144 | 432 | 415 |
| All gold sessions in the grouped results | 723 | 720 | 723 |
| Same session set as the expanded scan | 760 | 760 | 760 |
| Same ordered chunks as the expanded scan | 760 | 760 | 760 |

The grouped search matched the expanded scan's ordered selections on all 760 answerable questions per input. It covered more gold sessions than ordinary top-five retrieval. At equal chunk count, alias coverage fell from 287 to 191 in caption and from 268 to 159 in omni. Opening the corresponding full sessions raised coverage to 432 and 415 respectively, at the cost of reading more text.

**Use grouping to find distinct sessions.** Keep the existing reader inputs until a second pass has located supporting passages within those sessions. Directly replacing the reader's evidence with one representative chunk per session loses many of the literal clues measured here.

## First loss in the actual reading path

Each row gives the first failed check. Together the rows partition all 760 answerable items for each input. For example, the citation-selection row includes answered cases with a match in the top twelve but none in any cited chunk. The extraction row means a selected chunk contains an alias that never appears in the final response.

| Stage | Text | Caption | Omni |
| --- | ---: | ---: | ---: |
| Alias absent from all sessions | 608 | 324 | 342 |
| Present in history, absent from the twelve candidate chunks | 18 | 65 | 73 |
| Alias in candidates, reader abstained | 85 | 221 | 196 |
| Answered, selected chunks lack the alias | 21 | 73 | 86 |
| Selected chunks contain it, extracted text omits it | 8 | 52 | 37 |
| Response contains it, required citations incomplete | 9 | 15 | 15 |
| Alias in response and complete gold citations | 11 | 10 | 11 |

## Abstentions

| Measure | Text | Caption | Omni |
| --- | ---: | ---: | ---: |
| Correct abstentions out of 135 | 102 | 94 | 89 |
| False abstentions out of 760 | 416 | 392 | 383 |
| False abstentions with an alias in the top five chunks | 63 | 167 | 154 |
| False abstentions with an alias in the five chunks' parent sessions | 83 | 239 | 222 |
| Top-score AUC among abstentions | 0.627 | 0.614 | 0.589 |

AUC here is the probability that an answerable question the reader declined has a higher top retrieval score than an unanswerable question it correctly declined. Ties count as one half. This uses only declined cases and fits no threshold. The distributions overlap, so the top score by itself offers limited discrimination.

## Date and label audit

All 895 questions provide `question_date`, and none provides a nonempty `question_timestamp`. Every history includes a session dated after the question date. **755 of 760** answerable questions have at least one such gold session. Enforcing the question date as a hard cutoff would discard labeled evidence. This runner uses the supplied question verbatim, includes the displayed session timestamps and applies no date filter. The [upstream retrieval implementation](https://github.com/HKUST-KnowComp/MOSAIC/blob/9d3efe84290b0b7869cac653cdb5bc35e10b7d78/evaluation/rag/eval_rag_text.py#L284-L329) makes time filtering configurable.

The set of sessions with a message-level `has_answer` flag differs from `answer_session_ids` on 30 of 895 questions. Scoring uses the latter. Neither field, the reference answer, the alias list nor any hidden plan is added to searchable text.
