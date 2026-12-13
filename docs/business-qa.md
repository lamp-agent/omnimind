# Bilingual business QA diagnostic

This [fixture](../benchmarks/fixtures/business-qa.json) contains 22 short, fictional business documents in a single searchable collection. Its 32 questions test whether a reader can return one exact fact with the right evidence or decline when the documents leave the answer open. The cases include similar identifiers, dates, policy exceptions, competing versions, ambiguous terms and table rows.

| Question language | One exact answer | Must abstain | Total |
| --- | ---: | ---: | ---: |
| Chinese | 10 | 10 | 20 |
| English | 6 | 6 | 12 |
| Both | 16 | 16 | 32 |

The original UTF-8 file uses LF line endings. The [runner](../benchmarks/business_qa.py) checks its SHA-256, `77ac1e773d81d925acf43bc3aa285ba00037f0db104e036ed07040e06b2ac46c`, the class counts and every annotated substring before ingest.

## Measured results

The [local run](../benchmarks/results/business-qa.json) used the same 22 documents, six-result limit and exact local retrieval for all four readers. The 32 cases were authored separately from model development. We fixed the fixture and the product reader before scoring. Both chat modes used the [same 9B model](fact-reader.md#local-setup) with the same sampling controls. Span and quote used the same TinyRoBERTa weights.

| Reader | Exact with location / 16 | Correct refusals / 16 | Passed / 32 | Chinese / 20 | English / 12 | Exact / attempted |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Default passages | 0 | 11 | 11 | 7 | 4 | 0/15 |
| Span | 2 | 15 | 17 | 10 | 7 | 2/6 |
| Quote + 9B | 3 | 16 | 19 | 10 | 9 | 3/3 |
| Fact + 9B | 12 | 15 | 27 | 16 | 11 | 12/14 |

The fact reader returned 13 answers on the 16 positives. Twelve matched both text and location. It declined three positives and answered one null incorrectly. Quote answered only three questions and got all three right. The sample is too small for a business accuracy guarantee. The [independent article test](grounded-qa.md#panel-c-paired-comparison) gives a different estimate on different material.

## Reproduce

Use a dedicated process from the repository root. The default reader needs only the base installation and the bundled data. It works offline.

~~~sh
python -m pip install -e .
unset OMNIMIND_ANSWER_URL
python -m benchmarks.business_qa --reader default --output work/qa-business/default.json
~~~

The optional [span reader](span-model.md) requires its local model files and dependencies. Set `OMNIMIND_SPAN_PATH` to the verified snapshot before running either `span` or [`quote`](quote-reader.md). Keep the answer URL unset for `span`.

~~~sh
python -m pip install -e ".[span]"
export OMNIMIND_SPAN_PATH="$PWD/models/tinyroberta-squad2"
export OMNIMIND_SPAN_MIN_MARGIN=8.0
python -m benchmarks.business_qa --reader span --output work/qa-business/span.json
~~~

The `quote` and `fact` readers send questions and selected passages to a chat server. The fact reader may send a proposed answer for verification and runs without the span model. Start a trusted local server separately and use its public model alias. The commands below use the [local chat setup](quote-reader.md#local-reproduction) on port 8181.

~~~sh
export OMNIMIND_ANSWER_URL=http://127.0.0.1:8181/v1/chat/completions
export OMNIMIND_ANSWER_MODEL=Qwen3.5-9B-Q4_K_M
python -m benchmarks.business_qa --reader quote --local-quote --output work/qa-business/quote.json
python -m benchmarks.business_qa --reader fact --local-quote --output work/qa-business/fact.json
~~~

Both chat modes require explicit `--local-quote` approval and the exact URL form `http://127.0.0.1:<port>/v1/chat/completions` with a port from 1 to 65535. The runner rejects hostnames, credentials in URLs, extra path components and query strings. The client disables redirects and environment proxies. Check the server's logging and forwarding settings separately.

Without `--output`, the command prints one aggregate JSON report. Python callers can use `benchmarks.business_qa.evaluate(reader="default")` or `evaluate(reader="fact", allow_local_quote=True)`. Omitting the reader uses `OMNIMIND_ANSWER_READER`, which defaults to `default`. Run each evaluation in its own process because it temporarily changes process-wide environment variables.

## What counts as correct

Each run creates a temporary index, uses the built-in local encoder and exact search, and disables reranking and enrichment. Every document gets the same neutral title, its own source ID and one segment. Even documents describing competing policy versions remain separately searchable. The runner verifies the ingested bytes and full segment text, then calls `KnowledgeBase.answer` once per question with one hop and `limit=6`. Each reader controls its own candidate selection. Only the document text is indexed. The reader receives no reference answers, source targets, coordinates or annotation notes.

* **Answerable.** After trimming the outer whitespace the response must contain exactly the reference text followed by a space and `[1]`. Case, punctuation and internal whitespace matter. The response must be grounded and cite one current evidence record with one verbatim support. The runner resolves the citation through the knowledge base and checks the source, revision, text and offsets. A support's segment-relative offsets are converted to zero-based Python Unicode character positions in the original document, with an exclusive end. Three cases repeat the same answer string in a document. Only the annotated occurrence earns credit.
* **Unanswerable.** The response must be ungrounded, have no citations or supports, and contain either the standard OmniMind abstention or an empty string. A guess labeled as ungrounded still counts as an attempted answer. Operational failures abort the run.

`primary` is the sum of correct grounded answers and correct abstentions divided by all 32 questions. Always abstaining scores 0.5. The report includes both counts, separate rates by language and the following diagnostics.

| Field | Meaning |
| --- | --- |
| `answerable.answer_em` | Fraction of positive cases with a grounded response whose text matches after removing trailing citation markers |
| `answerable.verified_support` | Fraction of positive cases with resolvable, correctly anchored quotations, even if the fact is wrong |
| `answerable.grounded_em` | Fraction of positive cases passing every exact-answer and evidence check |
| `null.correct_abstention` | Fraction of negative cases with a valid abstention |
| `grounded_precision` | Correct grounded answers divided by all attempted answers, or JSON null when there are none |
| `median_answer_ms` | Median wall time inside the answer call, including retrieval and any model request, excluding ingestion and scoring |

The script returns aggregates only and removes its index on exit. The public fixture includes the annotations for manual review. Questions share source documents, and a single change moves the overall score by 3.125 percentage points. Use this small, authored set to diagnose regressions. It cannot establish production accuracy, general multilingual quality or a leaderboard ranking. The strict single-fact metric also gives no partial credit to a useful explanatory passage from the default reader.
