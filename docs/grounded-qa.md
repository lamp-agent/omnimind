# End-to-end question answering on a fixed document library

This benchmark calls `KnowledgeBase.answer` with an original search query. It checks retrieval, short-answer extraction, the exact coordinates of the cited text and abstention. Three panels use separate libraries of 400 full articles each. Every reader on a panel receives the same library. The task is a balanced retrieval experiment derived from Natural Questions.

Panel A was the first experiment. Its development questions informed the span threshold and subsequent reader design. We used Panel B for a fresh validation after freezing the methods. Panel C tests four readers on articles disjoint from both earlier panels under the documented identity checks. Scores should be compared **within one panel** because both the questions and the candidate documents change across panels.

## Panel C paired comparison

**The fact reader passed 204 of 350 questions (58.29%).** It returned 44 answers with an exactly matching location and correctly declined 160 questions. The [quote reader](quote-reader.md) with the same 9B model passed 190 (54.29%). Their four-point difference is inconclusive. The paired 95% interval runs from −0.57 to +8.57 percentage points. The fact reader stays opt-in.

[Aggregate results](../benchmarks/results/grounded-qa/panel-c.json) · [Locked settings](../benchmarks/results/grounded-qa/panel-c-settings.json) · [Tested code](https://github.com/lamp-agent/omnimind/commit/55cf790f65b5728530d188a4dd49f6da42dfe5bb) · [Reproduction](fact-reader.md#reproduce-the-paired-test)

| Measurement | Default passages | Span | Quote + 9B | Fact + 9B |
| --- | ---: | ---: | ---: | ---: |
| Strict passes / 350 | 43 | 162 | 190 | **204** |
| Primary score | 12.29% | 46.29% | 54.29% | **58.29%** |
| Stratified bootstrap 95% interval | 9.14–15.71% | 42.57–50.00% | 50.86–58.00% | 54.57–62.00% |
| Answered among the 175 positives | 145 | 69 | 71 | 87 |
| Answer text matches | 0 | 26 | 51 | 58 |
| Answer text and source position match | 0 | 18 | 31 | 44 |
| Answer contains reference and citation covers it | 27 | 20 | 32 | 53 |
| Mean token F1 on positives | 0.0445 | 0.2034 | 0.3380 | 0.3994 |
| Correct refusals / 175 nulls | 43 | 144 | 159 | 160 |
| False answers on nulls | 132 | 31 | 16 | 15 |
| Strict matches / all answers returned | 0/277 | 18/100 | 31/87 | 44/102 |
| Median answer time in this run | 33 ms | 311 ms | 598 ms | 598 ms |

Refusing every question passes 175/350 by construction. All readers put the right article first on 155/175 positives and retrieved an accepted answer span in the first ten chunks on 113/175. The latter counts only the first search. The fact reader can also read introductory text from the first article. Fourteen of its 58 exact text matches missed the annotated position. Of its 102 responses, 44 passed the strict test, 14 matched the text alone, 29 missed the text on a positive question and 15 answered a null. Each response had resolvable, literal support under the mechanical checks. That check cannot establish that the cited text answered the question.

### What changed on the same questions

In the following table, wins count questions only the fact reader passed. Losses count questions only the other reader passed. Pairing matters because the readers often pass the same questions.

| Control | Wins / losses | Both pass / both fail | Fact minus control | Paired 95% interval | Two-sided exact p | Holm-adjusted p |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Default passages | 164 / 3 | 40 / 143 | +46.00 pp | +41.14 to +50.86 pp | 8.30 × 10⁻⁴⁵ | 2.49 × 10⁻⁴⁴ |
| Span | 65 / 23 | 139 / 123 | +12.00 pp | +6.86 to +17.14 pp | 0.00000850 | 0.0000170 |
| Quote + 9B | 41 / 27 | 163 / 119 | +4.00 pp | −0.57 to +8.57 pp | 0.1143 | 0.1143 |

The fact and quote readers differ on 41 positives (27 wins, 14 losses) and 27 nulls (14 wins, 13 losses). The extra 14 passes comprise 13 more exact positive answers and one more correct refusal. Since both the context selection and the answering method change, this comparison cannot attribute gains to the second check alone. Passage extraction is a particularly weak control for exact short answers. The broader containment measure credits some longer, useful answers.

We fixed the product, settings, weights and analysis before selection. The 350 C test questions come from distinct articles. The 50 reserved questions received no model queries. We resampled whole question pairs within the two answerability classes, with replacement, 10,000 times using seed 42. The intervals use sorted draws at zero-based positions 250 and 9,750. Two-sided exact McNemar tests use only discordant pairs. Holm correction covers the three comparisons above. The displayed confidence intervals are individual intervals. The intervals and tests describe this custom task under its sampling assumptions. No external system entered this test.

The same local encoder, one-hop exact search and initial catalog snapshot served all four conditions. The [fact reader](fact-reader.md) and quote reader both used Qwen3.5-9B Q4_K_M with an 8,192-token context. The span and quote readers used the pinned TinyRoBERTa weights. The run measured wall time inside the answer call, excluding server startup and scoring. Other local checks sometimes shared the machine. Treat timings as descriptive. The settings file lists source digests with LF line endings and separately records the four files that had CRLF on the test machine.

## Panel B, independent validation

**The quote reader passed 177 of 350 questions (50.57%).** It gained 16 correct answers with exact supporting locations and lost 14 points to false answers compared with always abstaining. The resulting two-question advantage is inconclusive. Its 95% interval includes the fixed 50% abstention baseline.

| Held-out measurement | [Default sentences](../benchmarks/results/grounded-qa/default-test-b.json) | [TinyRoBERTa spans](../benchmarks/results/grounded-qa/span-test-b.json) | [TinyRoBERTa + Qwen quotes](../benchmarks/results/grounded-qa/quote-test-b.json) |
| --- | ---: | ---: | ---: |
| Primary score | 39/350 (11.14%) | 169/350 (48.29%) | 177/350 (50.57%) |
| 95% bootstrap interval | 8.00%–14.29% | 45.14%–51.14% | 47.71%–53.43% |
| Grounded EM | 0/175 | 13/175 | 16/175 |
| Correct abstentions on nulls | 39/175 | 156/175 | 161/175 |
| False answers on nulls | 136/175 | 19/175 | 14/175 |
| Grounded precision across all answers | 0/282 | 13/91 | 16/89 |
| Gold article ranked first | 162/175 | 163/175 | 163/175 |
| Gold span in first chunk | 36/175 | 36/175 | 36/175 |
| Gold span within first 10 chunks | 119/175 | 119/175 | 119/175 |
| Answer supplied on answerable questions | 146/175 | 72/175 | 75/175 |
| Answer EM | 0/175 | 21/175 | 32/175 |
| Mean token F1 | .0428 | .1572 | .2222 |
| Cited chunk covers gold | 36/175 | 24/175 | 23/175 |
| Quoted support covers gold | 17/175 | 15/175 | 16/175 |
| Contains with gold citation | 18/175 | 15/175 | 18/175 |
| Answer supplied but fails short-answer EM | 146/175 | 51/175 | 43/175 |
| Abstained despite an answer | 29/175 | 103/175 | 100/175 |

The quote reader returned 89 answers. All 89 quotes could be dereferenced and located in the original text. Of the 32 exact short answers, 16 also matched an approved location. Repeated or otherwise valid occurrences outside the marked interval receive no credit on grounded EM. The remaining 57 responses comprise 43 short-answer mismatches and 14 answers to null questions.

Compared with the standalone span reader, the quote configuration added three grounded exact matches and five correct abstentions. This comparison changes both the span proposal threshold and the final decision rule. It cannot isolate the contribution of the chat model. The intervals above describe each method separately.

## Panel A, first experiment

**The short-answer reader passed 170 of 350 held-out questions (48.57%).** It answered 20 questions with an exact supporting span and correctly declined 150 nulls. An always-abstaining system would pass 175 of 350. The reader's 95% interval includes that 50% baseline. These results do not establish reliable end-to-end factual answering.

| System and split | Grounded EM | Correct abstentions | Overall | 95% bootstrap interval |
| --- | ---: | ---: | ---: | ---: |
| [Default, development](../benchmarks/results/grounded-qa/default-dev.json) | 0/25 | 4/25 | 8.00% | 2.00%–16.00% |
| [Span, development](../benchmarks/results/grounded-qa/span-dev.json) | 5/25 | 23/25 | 56.00% | 46.00%–66.00% |
| [Quote, later development](../benchmarks/results/grounded-qa/quote-dev-a.json) | 5/25 | 24/25 | 58.00% | 50.00%–66.00% |
| [Default, held out](../benchmarks/results/grounded-qa/default-test.json) | 0/175 | 44/175 | 12.57% | 9.43%–16.00% |
| [Span, held out](../benchmarks/results/grounded-qa/span-test.json) | 20/175 | 150/175 | 48.57% | 45.14%–52.00% |
| Always abstain, held out | 0/175 | 175/175 | 50.00% | fixed by design |

### Where performance is lost

The first eleven rows below concern only the 175 answerable questions. The default reader quotes sentences. The broad metric gives it credit when the answer contains the short reference and a citation resolves to its annotated location. On that measure the default reader succeeded 24 times and the span reader 23 times.

| Held-out measurement | Default sentences | TinyRoBERTa spans |
| --- | ---: | ---: |
| Gold article ranked first | 161/175 | 160/175 |
| Gold span in first chunk | 44/175 | 44/175 |
| Gold span within first 10 chunks | 122/175 | 123/175 |
| Answer supplied | 139/175 | 69/175 |
| Answer EM | 0/175 | 23/175 |
| Mean token F1 | .0480 | .1882 |
| Cited chunk covers gold | 50/175 | 34/175 |
| Quoted support covers gold | 22/175 | 22/175 |
| Contains with gold citation | 24/175 | 23/175 |
| Answer supplied but fails short-answer EM | 139/175 | 46/175 |
| Abstained despite an answer | 36/175 | 106/175 |
| False answers on the 175 nulls | 131/175 | 25/175 |
| Grounded precision across all answers | 0/270 | 20/94 |

All 94 answers from the span reader had a reference that could be resolved and a literal quote that matched the referenced text. Only 20 matched both the answer and its annotated position. Three answers matched the expected text but missed the approved position. A valid link to a literal excerpt alone provides little assurance that the excerpt answers the question. The improvement over the default reader on the primary score came mostly from declining 106 additional null questions.

## Source and scope

Google's [Natural Questions](https://ai.google.com/research/NaturalQuestions/download) includes search queries, Wikipedia pages and independent human annotations. We use the original development data with five annotations per question. [Google's format documentation](https://github.com/google-research-datasets/natural-questions) defines the short and long answers and their byte and token offsets. The [dataset card](https://huggingface.co/datasets/google-research-datasets/natural_questions) identifies the [CC BY-SA 3.0 license](https://creativecommons.org/licenses/by-sa/3.0/). Credit goes to the Natural Questions authors and Wikipedia contributors. See [Kwiatkowski et al., 2019](https://aclanthology.org/Q19-1026/).

All three panels use the same pinned `dev` release. Each row lists the input shard for a panel and the earlier shards required to reproduce its exclusions.

| Panel | Original shard | Source questions | Parquet bytes | Earlier shards required |
| --- | --- | ---: | ---: | --- |
| A | [Zero](https://huggingface.co/datasets/google-research-datasets/natural_questions/blob/e8103d566bef4154c2c12b17c6095ec5275840cc/dev/validation-00000-of-00007.parquet) | 1,119 | 185,560,593 | None |
| B | [One](https://huggingface.co/datasets/google-research-datasets/natural_questions/blob/e8103d566bef4154c2c12b17c6095ec5275840cc/dev/validation-00001-of-00007.parquet) | 1,119 | 197,099,510 | Zero |
| C | [Two](https://huggingface.co/datasets/google-research-datasets/natural_questions/blob/e8103d566bef4154c2c12b17c6095ec5275840cc/dev/validation-00002-of-00007.parquet) | 1,119 | 190,921,063 | Zero and one |

Derived pages, questions, answers, indices and local diagnostics stay out of version control. Preserve attribution and share-alike terms if redistributing adapted materials.

**What “unanswered” means.** All five annotators found no long answer, short answer or yes/no answer on the associated page. Other documents in this collection may still answer the question. An answer sourced elsewhere can therefore count as a false answer here. An all-null annotation does not prove a fact is unknown. Short answers can also occur at other valid locations. Our exact metric only credits annotated locations. These limitations apply to every system in the comparison.

## Selection and rendering

* Use one question per distinct page. Order examples by SHA-256 of `nq-v1/` plus the original ID. Deduplicate on normalized page title and question, then on rendered document bytes. Normalization uses Unicode NFKC, case folding and collapsed whitespace. The [selection code](../benchmarks/grounded_qa.py) takes up to 225 candidates per class before mapping offsets, then retains the first 200 valid, distinct documents per class.
* Exclude every question with a yes/no annotation. For the answerable group require at least two annotators independently selecting the **same single contiguous span**, matching both original token and HTML byte coordinates. Accept all such alternatives that have visible text and no intervening markup token. For the null group require unanimous absence of both long and short answers. Partial agreement and long-answer-only examples are excluded.
* Render the **whole page** from the supplied non-HTML tokens, preserving their text. Use block boundaries for line breaks, spaces for other markup tokens and gaps with visible bytes, and no separator for adjacent tokens. This is a reproducible plain-text representation. Formatting, table structure and inline markup can differ from an on-screen Wikipedia page. Record both the original byte and token coordinates and the corresponding Unicode code-point coordinates in this rendering.
* Within each panel the first 25 retained examples per class form a 50-question development split. The remaining 175 per class form the 350-question held-out split. Both come from the same public development shard. Each page and query belong to one split, and all 400 full pages in a panel remain searchable in both of its splits. A foundation model may have seen these public materials before. This split does not reproduce Google's private test set.
* Sort candidate documents by the SHA-256 of each UTF-8 rendering. Use only that opaque digest with a `.txt` suffix as source and title. A totals 12,801,113 Unicode characters and generated 16,599 chunks. B totals 13,912,739 characters and generated 17,939 chunks. C totals 14,007,938 characters and generated 18,156 chunks. The only text supplied at query time is the original question. The retriever never receives the annotated page identity, title, location, candidate answer or answerability label.
* Construct B after reconstructing A and verifying all three A manifest hashes. Exclude any B candidates matching A on normalized page title, page identity from the Wikipedia URL, normalized question or normalized body text. Apply the same selection and rendering rules. Verify both question-panel hashes before publication. Only the 350 held-out B questions enter the comparison. The other 50 B questions were reserved and did not inform model development. Their articles stay in the library.
* Construct C with the same procedure after rebuilding both A and B and checking each panel's manifest. Exclude the union of both earlier panels' identities, including their reserved questions. Verify that no question ID or exact document digest recurs. Keep the first 50 C questions reserved. Freeze the C library and both split hashes before opening the evaluation to any reader.

| Frozen input for A | SHA-256 |
| --- | --- |
| Source Parquet | `348fb27f787e68e1c6389d0fdc3453a41fc66321ec30a2f3c451f1ef82d07c20` |
| Sorted library digests | `a54b29746427791d2595ea55eb885a44bc655dc00b48cbd4b9d6050785ac5d64` |
| Development questions and gold | `9ba81d7b29b44d5953e05566161967afeb68e89eaf925853d1f13e97af975c4c` |
| Held-out questions and gold | `417b47c3c7fb68c8271b4d0c55f048b36e19e0b6a6120a5f35f156b17d411cc3` |

| Frozen input for B | SHA-256 |
| --- | --- |
| Source Parquet | `5be65bc20b859c5ca6041043507fbc8f34224192a70e5e767dcb2876f04468a4` |
| Sorted library digests | `5dc0f11922ea02da1441544d943d5cdb084896445865f845dd890d6ca7025149` |
| Reserved development questions and gold | `58f3f3bcafbae16abf019b72aca1a9f3f01cb388e0346884dd91421ddbf353b5` |
| Held-out questions and gold | `fb64f867e784f74d270ae07d6a42ec0878bba4748ad70880c88c1ac7b9981de8` |

| Frozen input for C | SHA-256 |
| --- | --- |
| Source Parquet | `d639409b817ceceacf3b2538fed27065ff296793c158707e9e07f3ab2f737a9d` |
| Sorted library digests | `2ed17dfc1251d13aa16a00a52252f3b6b9d93b961bd5e23934f7127c766db172` |
| Reserved development questions and gold | `0b1fd535cf353dfb08bf38a58252615b7d5356c0acdbad13cac2ab30121ddb38` |
| Held-out questions and gold | `f4cc42ed81f26c14d44ed6e0f63eaa692e7bbdf18fa1d048d2b994ac2cdce75a` |

**Data audit.** We joined the selected questions back to their source shards by original ID hash, checked question text and annotation votes, hashed all 1,200 rendered files and verified the corresponding originals and text coordinates in the three local catalogs. For A–B, A–C and B–C we found **zero exact matches** on each of six identities. These were the original question ID, normalized question, normalized article title, page identity parsed from the Wikipedia URL, rendered file bytes and normalized article text. Comparing the combined set of titles and URL identities also found no overlap for any pair. Related topics, paraphrases, repeated facts and training exposure to these public materials remain possible.

Each panel contains 200 unanimous nulls. The other 200 questions have 230 accepted alternatives in A, 218 in B and 232 in C, across both splits. We checked each alternative against the source token and byte coordinates. For A we also stripped HTML tags and decoded entities from each annotated byte slice. Of the 230 normalized slices, 224 matched the text rendering directly. The remaining six differed in quotation marks, dash transcription or spacing. Scoring uses the indexed token rendering.

## Readers and calibration

The default and span controls used the local-v2 encoder with exact retrieval, one hop, no reranker, no hosted answer API and a 160 MiB cache. The default reader selects supporting sentences. Its broad containment metric helps interpret its performance on short-answer questions. The optional [span reader](span-model.md) used the pinned English TinyRoBERTa SQuAD 2.0 INT8 model. This benchmark supplies Natural Questions material only. The default path requested 12 candidates and the span path 16. The latter considered up to eight distinct texts, deducted the natural logarithm of the one-based retrieval rank from each predicted answer-vs-null margin and accepted a score of at least 8.0.

The threshold was **calibrated on A's 50 development questions**. The rule was to check margins 0, 2, 4, 6, 8 and 10 in ascending order and choose the first retaining five grounded exact answers with at most two false answers on 25 nulls. That rule was chosen during development. We fixed the model, reader and threshold before scoring the span reader on A's 350 held-out questions and kept them unchanged for B. The reader file's SHA-256 during both runs was `f8e08539e75f36eec575c8a451cdf7d77e22a6466500eb0f3df56658cb2550c5`.

We then explored [a quote agreement reader](quote-reader.md#development-history) on the same A development questions. Its B run used Qwen3.5-2B Q4_K_M with up to three contexts around span proposals scoring at least −5.0. The chat model received the question and passages without an explicit answer field. The system accepted only an answer agreeing with one of the local span proposals. We kept this procedure fixed for B.

The CPU environment used Windows, Python 3.12.10, NumPy 2.5.5 and PyArrow 26.0.1. Span inference used ONNX Runtime 1.32.0, Tokenizers 0.23.3 and two intra-op threads. Timing covers the answer call including retrieval. It excludes indexing and the independent citation checks. Treat the reported latency as a diagnostic on a shared machine.

## Scoring

**Primary score** is the fraction of all questions that either pass grounded exact match on answerable questions or receive a clean abstention on null questions. The two groups have equal size, so always abstaining scores .5000. Check both components before interpreting any overall improvement. The 95% bootstrap interval resamples pages within each group, preserving the class counts, with 10,000 draws and seed 42.

| Measurement | Credit condition |
| --- | --- |
| Document Hit@k | One of the first k retrieved chunks comes from the annotated article. |
| Span Hit@k | A top-k chunk from that article contains an entire approved short-answer interval. |
| Answer EM | The complete answer matches one approved span after removing trailing numeric citation markers on each line and applying the same Unicode and whitespace normalization. |
| Token F1 | Best multiset F1 against approved answers using Unicode words and individual punctuation marks. Abstention on an answerable question scores zero. |
| Citation covers gold | A verified cited chunk includes an entire gold span at the correct source coordinates. |
| Contains with gold citation | The answer includes the complete sequence of reference tokens and a verified cited chunk covers that same reference at its annotated location. This gives a reader returning whole sentences a separate diagnostic. |
| Support covers gold | The quoted interval inside a verified citation covers a gold span. |
| Grounded EM | Answer EM and one verified support interval equal to the **exact start and end** of the same matched answer on the annotated page. |
| Correct abstention | The response marks itself ungrounded and supplies neither citations nor support excerpts. |
| Grounded precision | Number of grounded exact answers divided by all responses marked answered, including responses to null questions. Undefined when the system never answers. |

The harness observes the first retrieval inside `kb.answer` and scores its first ten chunks. The production readers can request different pool sizes. All returned citation IDs are resolved with `kb.evidence` as the same principal. Source, document, version, metadata and text must agree. The chunk must equal the original page slice. Citation numbers are one-based. Support coordinates are zero-based and end-exclusive within that chunk. We check the literal quote, then add the chunk's page offset to compare with the annotated page interval. A repeated string at the wrong location fails grounded EM.

## Reproduce

### Panel A

Use a checkout with the project installed. Download the original file into an ignored benchmark directory. An explicit `--prepare` rebuilds that panel from the source. Both readers use the same local index.

```sh
python -m pip install pyarrow==26.0.1
mkdir -p work/grounded-qa
curl -fL -o work/grounded-qa/validation-00000-of-00007.parquet \
  https://huggingface.co/datasets/google-research-datasets/natural_questions/resolve/e8103d566bef4154c2c12b17c6095ec5275840cc/dev/validation-00000-of-00007.parquet
export OMNIMIND_ENCODER=local OMNIMIND_AUDIO_MODE=off OMNIMIND_ANN=exact
export OMNIMIND_CACHE_MB=160 OMNIMIND_ANSWER_HOPS=1
export OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1
unset OMNIMIND_RERANK_MODEL OMNIMIND_ANSWER_URL

python -m benchmarks.grounded_qa --split dev --prepare
export OMNIMIND_ANSWER_READER=default
python -m benchmarks.grounded_qa --split dev --output work/grounded-qa/default-dev.json
python -m benchmarks.grounded_qa --split test --output work/grounded-qa/default-test.json
```

After [installing the optional dependencies and verifying the English snapshot](span-model.md), reuse the same index.

```sh
export OMNIMIND_ANSWER_READER=span
export OMNIMIND_SPAN_PATH=models/tinyroberta-squad2
export OMNIMIND_SPAN_MIN_MARGIN=8.0
export TOKENIZERS_PARALLELISM=false
python -m benchmarks.grounded_qa --split dev --output work/grounded-qa/span-dev.json
python -m benchmarks.grounded_qa --split test --output work/grounded-qa/span-test.json
```

For local development only, add `--private-trace` to an A development run. This writes question IDs and retrieved passages to `work/grounded-qa/dev-trace.json`. Keep it private. The runner refuses traces for the A held-out questions and both splits of B and C. Use a separate `--index-dir` for any different encoder.

### Panel B

Keep the A source Parquet file, the span model and the environment above. Use the same Python environment with PyArrow installed for every B run. The runner rebuilds the exclusion set and question panels in memory and checks the frozen hashes. It does not write B question files. The `--index-only` command prepares all candidate documents without issuing any questions.

```sh
mkdir -p work/grounded-qa-b
curl -fL -o work/grounded-qa-b/validation-00001-of-00007.parquet \
  https://huggingface.co/datasets/google-research-datasets/natural_questions/resolve/e8103d566bef4154c2c12b17c6095ec5275840cc/dev/validation-00001-of-00007.parquet
export OMNIMIND_ANSWER_READER=default
unset OMNIMIND_ANSWER_URL OMNIMIND_RERANK_MODEL
python -m benchmarks.grounded_qa --panel B --index-only
python -m benchmarks.grounded_qa --panel B --split test \
    --output work/grounded-qa-b/default-test.json
export OMNIMIND_ANSWER_READER=span
python -m benchmarks.grounded_qa --panel B --split test \
    --output work/grounded-qa-b/span-test.json
```

For the third reader, follow the [local quote reader procedure](quote-reader.md#local-reproduction) after indexing. Its explicit `--local-quote` flag authorizes the configured loopback model to process excerpts from this benchmark. Only use a trusted local server. The baseline runs used separate CPU processes restricted to two logical processors and isolated snapshots of the same B catalog while the quote reader was running. Sequential runs can reuse the prepared index.

### Panel C

Keep the A and B Parquet files in place. The C preparation step reads both earlier shards to rebuild the exclusion set and requires PyArrow. It can run without either of their indexes. If the original files live elsewhere, use `--data` for the C shard and `--source-a` and `--source-b` for the earlier shards. Run the following from a clean local shell to prepare the library without asking any questions.

```sh
mkdir -p work/nq-panelc
curl -fL -o work/nq-panelc/validation-00002-of-00007.parquet \
  https://huggingface.co/datasets/google-research-datasets/natural_questions/resolve/e8103d566bef4154c2c12b17c6095ec5275840cc/dev/validation-00002-of-00007.parquet
export OMNIMIND_ENCODER=local OMNIMIND_AUDIO_MODE=off OMNIMIND_ANN=exact
export OMNIMIND_CACHE_MB=160 OMNIMIND_ANSWER_HOPS=1
unset OMNIMIND_RERANK_MODEL OMNIMIND_ANSWER_URL
python -m benchmarks.grounded_qa --panel C --index-only
```

Check `work/nq-panelc/manifest.json` against the C values above and confirm 400 documents and 18,156 chunks in the preparation log. The adapter verifies all three source digests and the earlier manifests. It rebuilds the C question splits in memory, keeping both the questions and gold references out of the preparation output. The local index contains full candidate articles. Keep it private.

For a controlled evaluation, fix the reader and settings before scoring. Use `--panel C --split test` in the same environment as the A and B runs. The adapter reports the panel identifier, both exclusion corpus hashes and the C corpus, question and source hashes. Check those identifiers first when comparing multiple runs.
