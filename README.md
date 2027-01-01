# OmniMind

**Search a page, a sound or a moment. Give your agent the evidence.**

[![Verify](https://github.com/lamp-agent/omnimind/actions/workflows/checks.yml/badge.svg)](https://github.com/lamp-agent/omnimind/actions/workflows/checks.yml)

[简体中文](README.zh-CN.md) · [LampOS](integrations/lampos/README.md) · [MCP](docs/mcp.md) · [Chat](docs/chat.md) · [Shared library](docs/shared-library.md) · [API](docs/server.md) · [Evaluation](docs/evaluation.md) · [Docker](docs/deployment.md)

OmniMind is a self-hosted knowledge base for documents, images, audio and video. It keeps the original file and maps search results to immutable evidence IDs, ordered passages, PDF pages and time ranges. You can open a result, follow shared references, or use the evidence itself as a new query.

It runs on a laptop with no hosted services. The default CPU encoder compares lexical and measurable media features. For open-vocabulary cross-modal retrieval, use [EmbeddingGemma 2](docs/gemma.md), [E5-Omni-7B on CUDA](docs/e5.md), [both together](docs/e5.md#e5-with-embeddinggemma-2) or a [WeMM-Embedding-Omni server](docs/embeddings.md). No weights are bundled.

![The Tide example gallery in OmniMind, launched with omnimind tour](docs/assets/home-en.png)

Open [Chat](docs/chat.md) in the sidebar or in its own window. Select the documents cited in a reply to ask about a different passage in those same sources. The last 20 turns stay in this tab and are cleared on refresh. To look up an omitted subject without restricting the search to a file, [select earlier user questions](docs/chat.md#search-with-earlier-questions). Check them before sending. Changing the subject? Start with the current question alone.

## Try it locally

Use Python 3.11 or later and a recent SQLite build with FTS5 and JSON functions. On Windows, install the dependencies and double-click [Start-OmniMind.cmd](docs/local.md). The shortcut keeps lightweight and neural libraries separate. See the [PowerShell quickstart](README.zh-CN.md) for Windows. On Linux or macOS, run the following in a shell.

~~~sh
git clone https://github.com/lamp-agent/omnimind.git
cd omnimind
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
omnimind tour
~~~

Open [Tide](http://127.0.0.1:8766/) to [try all five formats](docs/tour.md) in a temporary, read-only library. Open the poster, listen to the chime, check the second page of the PDF or jump to a subtitle in the film. Press Ctrl+C to close the tour. For a quick check without a browser, run `omnimind tour --check`.

To create a persistent library and import the example documents, run these commands in the same terminal.

~~~sh
omnimind ingest examples/library -c exhibit
omnimind search "潮汐" -c exhibit
omnimind ask "Where is the Tide sound exhibit?"
omnimind serve
~~~

Open [the workspace](http://127.0.0.1:8765/) and try a photo or a short recording. Documents with the same source name in one collection publish new revisions. The [API reference](http://127.0.0.1:8765/api/docs) works offline. Stop the server with Ctrl+C.

For a folder you will keep editing, use [folder sync](docs/folder-sync.md) from the first import. `ingest` and `sync-folder` track separate sources. Using both on the same files can leave old copies in search results.

The CLI defaults to `.omnimind` under the current working directory. Set `OMNIMIND_HOME` for CLI, server or local MCP processes. The Windows launcher selects its own profile directory and accepts `-DataDirectory` to override it. Choose one encoder per index. Reimport the originals into a fresh directory when changing encoders. For multiple agents, [share a single service](docs/shared-library.md) with separate grants. For an existing installation, [back up and upgrade](docs/recovery.md#upgrade-an-installation).

For [local Gemma](docs/gemma.md#photo-input) or [E5](docs/e5.md), use `-RgbImages` in the [PowerShell launcher](docs/local.md) or set `OMNIMIND_IMAGE_INPUT=rgb` for the server. New photo imports and file queries bypass an extra JPEG encode. Existing images keep their embeddings until reimported. Check the counts in Settings.

## Check a support case

Run `omnimind demo` to see two manuals disagree about E17. After a correction, both passages support the same action. The example uses a temporary library and runs offline. For your own manuals, choose **Code lookup**, enter the model and firmware tags, then check a field across the selected passages. Open a citation to see the exact line.

[Offline walkthrough](docs/support-demo.md) · [Lookup and review](docs/evidence-review.md) · [60 synthetic tickets](docs/support-benchmark.md) · [Repeated query performance](docs/query-cache.md)

For business use, [check a ticket](docs/tickets.md) against the selected manuals or [resolve a policy](docs/policies.md) for a department and date. A [LampOS application](docs/lampos-tickets.md) can present the verified evidence directly. [Folder sync](docs/folder-sync.md) keeps the source collection up to date.

## What happens to a file?

1. [Extract](docs/media.md) bounded passages, pages, shots and synchronized waveforms. Optional [OCR, transcription and captions](docs/enrich.md) add a searchable text path.
2. Encode each segment and commit a version, evidence coordinates, links and the sparse and dense indexes together. Duplicate ingestion of an unchanged source is idempotent.
3. Search by text, file or evidence ID. The hybrid ranker combines FTS5, embedding similarity and query coverage. To find two events in order, use [sequence search](docs/server.md). A hit can link to neighboring passages and other sources mentioning the same explicit identifier.
4. [Answer](docs/answers.md) with local extracts or optional model synthesis. Enable [original media review](docs/perception.md) to send selected frames, pixels or audio to a configured model. Evidence locators come from the catalog. The workspace can seek to a timestamp and show previous revisions.
5. Connect multiple clients to one model process using the authenticated MCP bridge. Share selected collections through the [read-only MCP tools](docs/mcp.md) or [LampOS runtime extension](integrations/lampos/README.md). Both use the same engine. MCP's `kb_search_sequence` and LampOS's `omnimind_sequence` return two independently verifiable evidence IDs and their time gap.

## Working with evidence

- For one description spanning cuts, try `omnimind moments "first red, then blue, then green"`. Each [candidate interval](docs/server.md) links to its contributing segments. Replay the clip to confirm the event. If near misses are costly, [calibrate a minimum full-query score](docs/moment-calibration.md).
- For a broader set of sources, run `omnimind search "Tide" --group-by document`. This limits each source to one passage. The default keeps individual passages.
- [Link a sentence to an original image, recording or video segment](docs/bindings.md) from the workspace. The reader can follow that connection in either direction and highlight exact quotations.
- Upload a PDF mentioning Tide to the `exhibit` collection. Choose **PDF pages** or run `omnimind search-pages "Tide" -c exhibit` to see one passage per matching PDF page. The [optional page index](docs/pages.md) adds separate image and full-text vectors without changing existing citations.
- Choose **Docs & media** or run `omnimind search-attachments "Tide" -n 5 --attachment-limit 5`. This follows [explicit links across the document](docs/bindings.md#find-attachments-across-a-document), keeping both the search hit and the exact passage that introduced the file.
- [Compare two to six originals](docs/perception.md#compare-specific-originals) with an explicitly configured reviewer. The response must cite every selected item. Only send media that the model service is authorized to receive.
- Connect Codex, Claude and OpenClaw to one backend via [fourteen read-only MCP tools](docs/mcp.md). Business agents can call [nine LampOS tools](integrations/lampos/README.md) through the Agent API. Grant each caller its own collections. Explicitly grant the tools for [timed quotes](docs/moment-quotes.md), support tickets and dated policies as needed.

## Modes and boundaries

| Need | How |
| --- | --- |
| Offline smoke test | The default `local` backend needs no downloads after installation. It has no general language or vision understanding. |
| Neural search on one machine | Install `.[gemma]`, provide a local snapshot and choose `OMNIMIND_ENCODER=gemma`. |
| Find sounds by description | Add a [CLAP sound index](docs/clap.md) and optional [Chinese query translation](docs/translation.md). On Windows, [prepare the neural environment](docs/local.md) with Gemma, OCR, CLAP and the translator before opening [Start-OmniMind-Audio.cmd](Start-OmniMind-Audio.cmd). |
| Separately hosted inference | Set `OMNIMIND_ENCODER=wemm` and configure the [Transformers HTTP adapter](docs/embeddings.md). |
| Evidence-backed answers | Local extraction uses available text. Enable OCR, ASR or captions when the relevant information lives only in pixels or sound. |
| Multiple users | Configure `OMNIMIND_ACCESS_FILE` and named grants **before** making a network bind. Start with [the deployment notes](docs/server.md). |

OmniMind runs on a single node. Originals and derived data live on disk. Treat local filesystem access as administrative. Model endpoints you enable can receive private user data. Keep the default loopback listener private. The default search path scans authorized vectors in bounded blocks. The [exact vector cache](docs/vector-cache.md) can reuse a prefix even when the entire catalog exceeds its memory budget. Large installations should measure ingestion throughput, memory and query quality on their own data.

Use the [two-Agent configuration](integrations/lampos/agents/README.md#two-agents-in-one-application) to share public records while keeping each Agent’s notes private. The [LampOS Agent acceptance test](integrations/lampos/acceptance/README.md) exercises a local model, an in-memory gateway and two signed knowledge tools. It checks that the Agent retrieves the right manual and cites the exact evidence ID in its answer.

## Measurements

[中文评测总览](docs/scorecard.zh-CN.md) · [Reproducibility and scoring](docs/evaluation.md)

| Task | Observed result | How to interpret it |
| --- | --- | --- |
| [SciFact](docs/evaluation.md), 300 test questions, 5,183 documents | nDCG@10 of 0.6398 for independent BM25, 0.6794 for built-in lexical, 0.6793 for local hybrid, 0.7122 with [ONNX reranking](docs/rerank.md), 0.824 with Gemma dense and **0.833** with revised Gemma hybrid | We tuned on this test set. Local hybrid and built-in lexical were effectively tied. The revised hybrid gain over Gemma dense was inconclusive. See [paired intervals](benchmarks/results/scifact-gemma-v2-paired.json). |
| [ESC-50](docs/evaluation.md), 400 sounds against 1,600 | First result in the right class for **67%** with Gemma and 30% with local features | Fold 1 queries. This is audio retrieval, with 32 relevant sounds per query. |
| [ESC-50 descriptions](docs/audio-evaluation.md), 50 English and 50 Chinese scenes | Gemma 33/100, CLAP with translation 93/100, fusion **94/100** (49 English and 45 Chinese). Fusion nDCG@10 was 0.9210. | New prompts on the same gallery. Original English class prompts improved from 17/50 to 46/50. The one extra scene hit over translated CLAP is inconclusive. |
| [FSD50K uploader descriptions](docs/audio-captions.md), 256 queries for 256 individual recordings | Gemma 25, CLAP 113 and fusion **118** first-place hits. CLAP and fusion both found 233 targets in the first ten. | We corrected a silent-window ranking error after seeing these data. CLAP training includes this dataset family. This is a derived retrieval task. |
| [Sound order](docs/audio-sequence.md), 100 bilingual searches with reversed distractors | CLAP with translation ranked the right file first 99 times. **88/100** also covered at least half of each intended event with its corresponding evidence window. | Controlled compositions of ESC-50 sounds with 11 seconds of silence between them. |
| [XM3600 Chinese](docs/photo-fusion.md), 7,174 descriptions and 3,600 photos | nDCG@10 was 0.81326 for Gemma, 0.86530 for E5 and **0.88217** for equal-weight fusion. The dual model ranked 5,659 targets first. | The best of [12 public scores for this dataset revision and Chinese test split](benchmarks/results/xm3600-zh-references.json) in a fixed MTEB snapshot was 0.86535. Local measurements use two models for fusion. The task covers Chinese text-to-photo retrieval. |
| [Flickr8k](docs/vision.md), 1,000 test photos and 5,000 captions | Gemma R@1 **81.76%** text to image, **89.90%** image to text | CLIP ViT-B/32 scored 55.24% and 71.40%. Both models passed database replay on all 6,000 top-10 lists with the same per-model batch vectors. |
| [PE-Video](docs/video.md), 32 human-reviewed captions | Gemma found **31/32** videos first and all 32 within five results | Small fixed prefix of silent clips, without timing labels. |
| [Comparing two selected images](docs/compare-images.md), synthetic size probes | With explicit choices the 9B reviewer cited both images 24/24 times and chose the correct label **19/24** times. The earlier 2B run scored 12/24. | The 9B model got 8/12 pairs right in both orders. The same six pairs appeared in both languages. |
| [MomentBench subset](docs/moment.md), 16 videos with sound | Ordered retrieval raised first-place localization hits from 49 to **72/133** and top-five hits from 85 to **108/133** | Temporal IoU ≥ 0.5. All 24 no-answer queries also returned candidates by default. The public portion informed development. |
| [Document grouping](docs/mosaic-coverage.md), MOSAIC text | Of 760 answerable questions, the first five results contained all required sessions for **723** with grouping and 619 without it | Broader session coverage can cost detail. The number of caption queries with a literal match in the first five snippets fell from 287 to 191. |
| [ViDoRe V3 Finance EN](docs/vidore-reranked.md#finance-en-cross-domain-test), 309 English queries | With the HR recipe fixed, nDCG@10 was 0.5633 for equal fusion, 0.6082 for three signals, 0.6243 after adding document membership and **0.6414** with passage reranking. | Supplied page images and Markdown. [Published comparisons](docs/vidore.md#published-pipeline-comparisons) include 0.7667. |
| [ViDoRe V3 HR](docs/vidore-fusion.md), 318 English queries | nDCG@10 **0.5781** combining three rankings, **0.5870** with document membership. With the [local passage reranker](docs/vidore-reranked.md) this reached **0.6055**. The mean of page image and text cosines scored 0.5337. | The official HR test split was used for development, with supplied page images and Markdown. The final method also uses the identity of each page’s source document. |
| [Original attachments](docs/mosaic-links.md), 895 MOSAIC questions | Explicit links exposed **1,294/1,539** required files (84.08%) at fixed budget, up from zero without links. All required files surfaced for 542 of 760 answerable questions. | Measures access to evidence. Attachments surfaced for 132 of 135 unanswerable questions. |
| [Document-wide attachment search](docs/attachment-ranking.md) on the 0.4.0 research setup, up to five initial hits and five additional results | Found **1,452/1,539** required files (94.35%) and all required files on 677/760 answerable questions | The share of returned files marked as required fell from 51.80% to 39.98%. Reversing source order dropped recall to 54.91%. Media appeared for every unanswerable question. |
| [Earlier questions](docs/dialogue-history.md), 3,269 English follow-ups | Complete reference coverage in the first five hits rose from 1,289 to **1,538** when keeping two current leaders and using up to three earlier questions | On document changes this found 382 of 883, compared with 408 using only the current question. Validation data, retrieval only. |
| [MultiDoc2Dial follow-ups](docs/dialogue-retrieval.md), 3,269 validation turns | Complete reference coverage in the first five hits rose from 1,157 to **1,289** with an explicit mix of the previous predicted source and the authorized library | Automatically keeping only the previous top source dropped coverage to 642. This measures retrieval of English support spans. |
| [Short answers with exact locations](docs/grounded-qa.md#panel-c-paired-comparison), 350 held-out items from the Natural Questions development data | The [fact reader](docs/fact-reader.md) matched 58/175 answers, matched both text and location for 44/175 and declined 160/175 nulls, passing **204/350**. Quote with the same model passed 190/350. | Paired difference +4.00 percentage points, 95% interval −0.57 to +8.57. A stable lead over quote remains unproven. |
| [Business short answers](docs/business-qa.md), 22 fictional records | Fact passed **27/32**, comprising 12 exact positives and 15 correct refusals. | A small diagnostic with 20 Chinese and 12 English questions. Test on your own material before relying on it. |
| [Approximate search](docs/ann.md), 70,000 generated vectors | 97.8% top-10 overlap with exact search | Measures index fidelity, separate from relevance. |

The first [reader comparison](docs/mosaic.md) reserved 895 MOSAIC questions. For the 760 answerable questions, the 0.1.0 text retriever reached 92.92% session recall@5 and the default reader reached 35.00% citation F1. The other 135 questions test abstention. An experimental context reader lowered citation F1 across all three textual inputs, so the default stays unchanged. [All 10,765 referenced media files](docs/mosaic-media.md) passed local verification and decoding. The official end-to-end evaluation with original media and its judge remains open.

## Reproduce the evaluation

~~~sh
python -m pip install -e ".[dev]"
python -m pytest -q
python -m benchmarks --suite synthetic --output work/development.json
python -m benchmarks --suite transfer --output work/transfer.json
~~~

The generated suites check for regressions. Compare public scores within each task and model configuration. Public corpus adapters include BEIR and ESC-50. Bring the datasets separately and follow their terms. Scores for a model on its own cannot establish the quality of this pipeline.

[Apache-2.0](LICENSE) covers this repository's code. Models, test datasets and third-party libraries retain their own licenses.
