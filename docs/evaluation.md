# Replaying the retrieval and citation experiments

See [PDF page retrieval on ViDoRe V3](vidore.md) for published references and the separate text, image, [combined ranking experiment](vidore-fusion.md) and [passage reranking](vidore-reranked.md).

For a separate cost measurement without relevance judgments, see [exact vector search with a bounded cache](vector-cache.md).

These are system tests and local measurements. A high score on a generated fixture does not establish a general state-of-the-art result. The public text and audio sets measure different tasks and should never be averaged together.

## Additional public data evaluations

- [Support tickets](tickets.md) check answer text and citation coordinates on a pair of held-out product families. [Agent API tests](../integrations/lampos/acceptance/README.md) distinguish generated answers from [cards using verified tool results](lampos-tickets.md).
- [Table fields](pdf-tables.md) measure row and column attribution on known pages. They complement the separate page retrieval experiments.
- [Community support retrieval](public-support.md) pairs lexical and hybrid ranking on 2,906 questions against all 68,184 TeX posts. It includes reference results for the same dataset revision and query set.
- [Spoken phrases in longer tracks](moment-quotes.md#finding-a-recording-within-a-longer-track) separates the recording, playback interval and missing phrases across 73 public recordings.
- [Mandarin quotation](mandarin.md#mandarin-quote-retrieval) compares literal search and Han script conversion in timed speech. On 343 test phrases, first hits inside the target recording rose from 134 to 184. Both modes returned empty lists for all 343 edited phrases and 343 withheld sources.
- [Text descriptions of sounds](audio-evaluation.md) compare a general encoder, a dedicated sound encoder, local translation and fusion on 1,600 ESC-50 recordings.
- [FSD50K uploader descriptions](audio-captions.md) measure retrieval of individual recordings and include the effect of a silent-window correction.
- [Sound order](audio-sequence.md) checks both returned windows against known event intervals in recordings assembled from pairs of real sounds.
- [XM3600 Chinese](xm3600-zh.md) measures text-to-photo retrieval. [Equal-weight E5 and Gemma fusion](photo-fusion.md) scored 0.88217 nDCG@10 on original RGB photos. The catalog replay reused checked vectors. [Catalog replay](xm3600-catalog.md) separates image processing from ranking. The [Chinese scorecard](scorecard.zh-CN.md) explains the scope of each test.
- [Flickr8k](vision.md) covers image-to-text and text-to-image retrieval. [PE-Video](video.md) checks silent clip retrieval.
- [MOSAIC](mosaic.md) separates session recall, support for citations and refusal behavior on multi-session questions.

- [MomentBench](moment.md) checks localization on 16 videos with synchronized audio, including reordered sequences and negatives. The [threshold study](moment-calibration.md) measures how many correct matches are lost when reducing false positives.
- [MOSAIC session coverage](mosaic-coverage.md) measures grouped versus individual results. The [media verifier](mosaic-media.md) and [binding experiment](mosaic-links.md) distinguish access to original files from answering correctly.
- [Attachment order](attachment-ranking.md) compares eight ways to spend five extra result slots. It reports recall, source-order effects and the cost in additional media on unanswerable questions.
- [Earlier user questions](dialogue-history.md) compares eight retrieval policies for the same 3,269 English follow-ups, including queries where the relevant document changes.
- [MultiDoc2Dial](dialogue-retrieval.md) evaluates the source of the previous turn as a retrieval cue and measures the losses when the supporting document changes.
- [Natural Questions](grounded-qa.md) compares short answers, evidence offsets and abstention across three separate panels. Run the [four-reader comparison](fact-reader.md#reproduce-the-paired-test) on panel C or the [business diagnostic](business-qa.md) on 22 short fictional records. [Bilingual reader checks](reader-checks.md) test complementary facts, distractors and omissions in synthetic documents.

## Comparing selected images

Use [the paired image check](compare-images.md) to verify exact labels and
full citation coverage with a local visual reviewer. These synthetic inputs
are generated offline. The model runs only after an explicit opt-in.

## Run locally

From the repository root in a Python 3.11+ environment, install the project's development dependencies. A clean environment selects the offline encoder and extractive answerer.

```sh
python -m pip install -e ".[dev]"
python -m pytest tests/test_benchmarks.py
python -m benchmarks --suite synthetic --trace --output work/first.json
python -m benchmarks --suite transfer --trace --output work/transfer.json
```

The default runs generate files in a temporary directory, create a separate knowledge base, use one test principal with one collection, query through the Python API and delete the scratch data. They need no keys or hosted models. Configured inference endpoints are used if enabled. Check your environment when testing a different model. `--trace` adds per-query IDs, retrieved locators and scores. Reports omit original file contents, questions, system paths and answer bodies.

Re-run the **same** suite with a candidate configuration, changing the output filename. Compare the two trace reports using:

```sh
python -m benchmarks.compare work/candidate.json work/first.json
```

The comparator checks the corpus and query fingerprint, cutoff, rank unit, temporal criterion and query IDs. Changing the encoder requires a fresh index. For repeated scoring of a large external corpus, pass a **new, disposable** directory to `--index-dir work/eval/name` and reuse it only while the corpus, sample, extractor, tokenizer, embedding model and index format stay unchanged. Never point it to an application library. Delete or rotate benchmark caches when testing an ingestion change. The recorded index time includes cache lookup, if any. `--max-queries N` samples questions with the given seed while retaining the entire candidate corpus.

### CI gates

Define quality bounds **before** scoring a release. Example for a synthetic development smoke test:

```sh
python -m benchmarks.check work/first.json --mode hybrid --min recall@k=0.95 --min ndcg@k=0.9 --min qa.supported_fact_match=0.875 --min qa.abstention=1
```

Each `--min` or `--max` accepts one reported aggregate key and a finite numeric threshold. `@k` uses the report's displayed cutoff. Use `qa.` for answer metrics. With two trace reports, a candidate can also be checked against an existing run:

```sh
python -m benchmarks.check work/candidate.json --baseline work/first.json --min delta.recall@k=0 --min lower95.ndcg@k=-0.01
```

`delta.` tests the observed paired change and `lower95.` the lower endpoint of the paired interval. Exit 0 means all checks passed, 1 means a threshold failed, and 2 means invalid or missing inputs, including a query subsample. Choose a representative dataset and thresholds separately.

## Recorded results

[Machine-readable summaries](../benchmarks/results/) were measured on Windows, primarily with Python 3.12. The CUDA Gemma experiments below used Python 3.13. Timing includes an in-process search and any query-media decoding. Indexing, QA and retrieval are timed separately. These runs share a development machine with other work. Their latency numbers are diagnostics, unsuitable for hardware comparisons.

### SciFact

The [BEIR release](https://github.com/beir-cellar/beir#beir-datasets) provides English queries and relevance judgments. Download the publisher's [SciFact archive](https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip) separately under its dataset terms, verify the archive and unpack it. The archive used here had SHA-256 `536e14446a0ba56ed1398ab1055f39fe852686ecad24a6306c80c490fa8e0165`.

```sh
python -m benchmarks --suite beir --data /path/to/scifact --split test --k 10 --trace --output work/scifact.json
```

The BEIR reader requires `corpus.jsonl`, `queries.jsonl`, and `qrels/test.tsv`. It joins the title and body once, removes auxiliary fields and replaces each filename with an opaque hash. It indexes the full collection. Positive relevance grades come from the selected split. Use a distinct run per dataset. Datasets requiring special self-match removal, nonstandard labels or a different cutoff need their respective protocol.

The runs cover all 5,183 documents, 11,221 chunks, 300 test queries and 339 positive document judgments. The initial comparisons use a 128 MiB vector cache. Only the explicitly labeled ONNX row uses a learned reranker.

| System | Hit@1 | Recall@10 | MRR@10 | nDCG@10 |
| --- | ---: | ---: | ---: | ---: |
| [Independent BM25](../benchmarks/baseline.py) | .5267 | .7640 | .6084 | .6398 |
| [First hybrid, local-v1](../benchmarks/results/scifact-start.json) | .4833 | .7567 | .5765 | .6161 |
| [Intermediate hybrid, local-v2, earlier sparse analysis](../benchmarks/results/scifact-v2-plain.json) | .5000 | .7558 | .5883 | .6246 |
| [Dense, local-v2](../benchmarks/results/scifact.json) | .3467 | .5608 | .4276 | .4535 |
| [Lexical, Porter](../benchmarks/results/scifact.json) | .5633 | .8157 | .6437 | .6794 |
| [Hybrid, local-v2, Porter and revised fusion](../benchmarks/results/scifact.json) | .5633 | .8107 | .6446 | .6793 |
| [Hybrid + multilingual ONNX reranker](../benchmarks/results/scifact-reranked.json) | .6067 | .8271 | .6828 | .7122 |
| [Dense, EmbeddingGemma 2](../benchmarks/results/scifact-gemma.json) | .7300 | .9119 | .7979 | .8237 |
| [Initial hybrid, EmbeddingGemma 2](../benchmarks/results/scifact-gemma.json) | .6100 | .8934 | .7094 | .7492 |
| [Revised hybrid, EmbeddingGemma 2](../benchmarks/results/scifact-gemma-v2.json) | .7233 | .9502 | .7995 | .8327 |

The initial local hybrid lagged the independent baseline. Porter stemming and stronger weighting of lexical evidence were introduced after this observation. The later run is a regression comparison on the same split. Its nDCG@10 difference against the in-repository BM25 is +.0395 (paired bootstrap interval +.0189 to +.0621). Against the built-in lexical search the difference is −.0002 (−.0078 to +.0075). This experiment does not show a clear hybrid advantage over the stronger lexical configuration. The intermediate run changed more than one component. No individual change should be credited with the entire delta.

The [optional reranker](rerank.md) with the same Porter index improved nDCG@10 by [+.0329 over hybrid](../benchmarks/results/scifact-reranked-vs-hybrid.json) (interval +.0134 to +.0534) and [+.0724 over BM25](../benchmarks/results/scifact-reranked-vs-bm25.json) (+.0450 to +.1004). The Recall@10 interval versus hybrid crosses zero. Median latency rose from 92.4 ms to 1.93 s on the shared CPU. Evaluate latency requirements before enabling reranking.

#### Neural retrieval on the same questions

Configure the [local Gemma model](gemma.md) with CUDA BF16 and batch size one. The measured environment is given in the audio section below. Use a fresh index for this encoder and leave the optional reranker disabled.

```sh
python -m benchmarks --suite beir --data /path/to/scifact --split test --k 10 --modes hybrid dense --trace --output work/gemma-scifact.json
python -m benchmarks.compare work/gemma-scifact.json work/scifact.json --candidate-mode dense --reference-mode bm25
```

We independently checked all 300 top-ten document lists per mode against the supplied qrels. The [paired nDCG@10 gain](../benchmarks/results/scifact-gemma-paired.json) for neural dense retrieval was +.1839 over BM25 (interval +.1409 to +.2268) and +.1116 over reranked local hybrid (+.0743 to +.1493). Its median search latency on the test GPU was 124 ms. The corresponding initial hybrid lost .0745 in nDCG@10 compared with neural dense alone (interval −.1072 to −.0406). Both retrieval modes saw the same data and model, so this result motivated revisiting fusion.

The current command reproduces the revised fusion rule. It gives free-form questions more semantic weight and retains higher lexical weight for quoted literals and identifiers containing digits. We designed this change **after seeing results on the SciFact test split**. The replay reused the same 5,183-document index (11,221 segments), all 300 questions and no reranker. It measures regression on a development set. An unbiased estimate requires a fresh evaluation set.

The [paired nDCG@10 difference](../benchmarks/results/scifact-gemma-v2-paired.json) was +.0835 against the initial neural hybrid (interval +.0579 to +.1098) and +.1929 against BM25 (+.1557 to +.2293). Compared with neural dense retrieval, Recall@10 improved by .0383 (+.0200 to +.0600), while Hit@1 fell from .7300 to .7233. The nDCG@10 difference of +.0090 remains inconclusive because its interval spans zero (−.0070 to +.0238). Median search latency was 208 ms, with p95 of 263 ms on the shared GPU.

These figures describe this particular English text collection and this implementation's chunking and ranking protocol. Foundation-model training overlap with public materials cannot be ruled out. A direct claim about any public leaderboard would require its exact protocol, versioned competitor results and an independent comparison.

### Environmental sounds

Use the original [ESC-50 dataset by Karol J. Piczak](https://github.com/karolpiczak/ESC-50) under its terms, including the non-commercial restriction for the full set. The [pinned source](https://github.com/karolpiczak/ESC-50/tree/33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6) includes `audio/*.wav` and `meta/esc50.csv`. This repository redistributes no recordings.

```sh
python -m benchmarks --suite esc50 --data /path/to/ESC-50 --fold 1 --k 10 --trace --output work/esc.json
```

We define an **audio retrieval** task. Fold 1 supplies 400 probes and folds 2–5 supply 1,600 candidates. Filename hashes hide embedded class IDs. Each query has 32 relevant recordings sharing a class. Perfect Recall@10 would therefore be 10/32 = .3125, and all@10 is structurally zero. Hit@1 and nDCG@10 are more informative here. The official five-fold classification task uses a different measure and training procedure.

[First local-v2 run](../benchmarks/results/esc50-v2.json) had Hit@1 .2675, Recall@10 .0539, MRR@10 .3666 and nDCG@10 .1913. The chance top-one class match is .02. Pure waveform queries provide no lexical evidence, so both the dense and hybrid paths returned identical scores. A [second run](../benchmarks/results/esc50.json) using adaptive channel weights reached Hit@1 .3000, Precision@10 .1968, Recall@10 .0615, MRR@10 .3934 and nDCG@10 .2136. The nDCG@10 delta was +.0222 with a paired interval of +.0134 to +.0312. The update reused the same 1,600 indexed files and changed the waveform comparison. Development used queries from folds 2 and 4 against folds 3 and 5. Fold 1 had already been scored before the change. This replay illustrates the limits of the local handcrafted features.

| Audio-to-audio retrieval | Hit@1 | Precision@10 | Recall@10 | nDCG@10 |
| --- | ---: | ---: | ---: | ---: |
| [Local features, adaptive](../benchmarks/results/esc50.json) | .3000 | .1968 | .0615 | .2136 |
| [EmbeddingGemma 2](../benchmarks/results/esc50-gemma.json) | .6700 | .5605 | .1752 | .5877 |

The neural run used the same candidate and probe fingerprint. Both runs indexed 1,846 audio segments and were evaluated after deduplication by file. The [paired nDCG@10 gain](../benchmarks/results/esc50-gemma-vs-local.json) was +.3741 (interval +.3403 to +.4066). This task measures same-class retrieval of different environmental recordings, while the generated probes below measure similarity of short tones.

For the CUDA run, follow the [Gemma setup](gemma.md) using `OMNIMIND_ENCODER=gemma`, `OMNIMIND_GEMMA_DEVICE=cuda` and `OMNIMIND_GEMMA_DTYPE=bfloat16`. Repeat the ESC-50 command with `--modes hybrid`. The measured environment used an RTX 4090, Python 3.13.12, torch 2.12.1+cu130, torchvision 0.27.1+cu130, Transformers 5.27.1, offline inference, two OpenMP and MKL threads, one OpenBLAS thread and a PyTorch allocator limit of 9% of device memory. That memory cap was specific to the shared test machine.

#### Cross-modal category prompts

```sh
python -m benchmarks --suite esc50 --data /path/to/ESC-50 --fold 1 --k 10 --text-to-audio --modes hybrid --trace --output work/esc-text.json
```

Keep the same 1,600 candidates and use 50 text prompts, one per class. Each prompt is `the sound of ` followed by the literal category with underscores replaced by spaces. No class names are added to indexed filenames, captions or tags. Use the same `--index-dir` as audio retrieval for a given encoder, and a new directory per encoder. The two tasks use different query fingerprints to prevent accidentally pairing 50 text prompts with 400 audio probes.

[The offline handcrafted baseline](../benchmarks/results/esc50-text.json) returned no positive-score results for any of these 50 prompts. Its limited attribute vocabulary recognizes pitch and noise descriptors. Natural class names need a semantically trained encoder here.

[EmbeddingGemma 2](../benchmarks/results/esc50-text-gemma.json) placed a matching clip first on 17 of 50 prompts, with Precision@10 .2560, Recall@10 .0800, MRR@10 .4399 and nDCG@10 .2705. The [paired interval](../benchmarks/results/esc50-text-gemma-vs-local.json) for the nDCG@10 improvement was +.1904 to +.3565. Since 33 top results missed, evaluate your actual vocabulary before deployment. The neural run reused its existing audio index. It includes the first model load in query time, which explains the difference between median and mean latency.

### Generated diagnostics

- **Synthetic development** has 33 files, 40 answerable retrieval probes, 16 of those with fact references, and four more unanswerable questions. The fixtures mix similar Chinese names, English roles across years, PDF pages, JPEG perturbations, short tones, a video soundtrack and visual negatives. [First run](../benchmarks/results/synthetic-start.json) identified image-only versus soundtrack dilution and overly conservative answers. This suite informed implementation choices.
- **Transfer** uses 43 independent files, 54 retrieval probes and six unanswerable cases. Of the 54, 24 also have reference answers. The fixtures introduce venue changes, multipart questions, arpeggios with pitch drift and noise, cropped or compressed artwork, and video probes at varying offsets. The [first transfer run](../benchmarks/results/transfer-start.json) was performed before sharing failures with implementation owners. Its hybrid Recall@5 was .8333, full fact-and-citation match 18/24, and abstention 5/6. The misses included cuts between visually distinct scenes with similar background colors. [The scene-change experiment](../benchmarks/results/transfer-cuts.json) improved mean best temporal IoU@5 from .5317 to .9765. This is an intermediate result. All subsequent runs are development regressions.

| Generated suite and stage | Hybrid R@5 | Hybrid nDCG@5 | Supported fact match | Correct abstention |
| --- | ---: | ---: | ---: | ---: |
| [Development, first run](../benchmarks/results/synthetic-start.json) | .9375 | .8236 | 4/16 | 4/4 |
| [Development, replay](../benchmarks/results/synthetic.json) | 1.0000 | .9920 | 16/16 | 4/4 |
| [Development, EmbeddingGemma 2](../benchmarks/results/synthetic-gemma.json) | .8250 | .7966 | 16/16 | 4/4 |
| [Development, initial Gemma + signal](../benchmarks/results/synthetic-joint-start.json) | .8250 | .8148 | 16/16 | 4/4 |
| [Development, intermediate Gemma + signal with tonal agreement](../benchmarks/results/synthetic-joint.json) | 1.0000 | .9898 | 16/16 | 4/4 |
| [Development, final Gemma + signal](../benchmarks/results/synthetic-joint-final.json) | .9875 | .9815 | 16/16 | 4/4 |
| [Transfer, first run](../benchmarks/results/transfer-start.json) | .8333 | .8265 | 18/24 | 5/6 |
| [Transfer, scene-cut change](../benchmarks/results/transfer-cuts.json) | 1.0000 | 1.0000 | 18/24 | 5/6 |
| [Transfer, replay](../benchmarks/results/transfer.json) | 1.0000 | 1.0000 | 24/24 | 6/6 |

To repeat the neural run, follow [the pinned local Gemma setup](gemma.md), use a fresh index and repeat the synthetic command. The recorded CPU run used FP32, PyTorch 2.15.0+cpu, Transformers 5.27.1, six OpenMP and MKL threads, and one OpenBLAS thread. The local and neural development replays used the same 52 chunks. The neural encoder retrieved the target videos for all four text prompts, but only one of four target tones from standalone recordings and zero of four tone-to-video matches in the first five results. Simple generated tones favor engineered signal features. The initial joint scoring rule improved nDCG@5 from .7966 to .8148, but left Recall@5 unchanged at .8250.

A subsequent `OMNIMIND_ENCODER=gemma+signal` run reused all 33 cached documents. It gave extra weight to matching pitch for audio probes with highly concentrated spectra. This recovered the seven missing tone-based targets. The [paired Recall@5 change](../benchmarks/results/synthetic-joint-vs-initial.json) was +.1750. That CPU run used five OpenMP and MKL threads and one OpenBLAS thread. These fixtures motivated the new scoring logic. Its benefit for real-world recordings needs a separate comparison.

The final joint replay exposed a trade-off from the revised query weighting. All 40 probes returned a relevant result first, but only 39 retrieved all required evidence in the first five hits. For the bilingual two-document question `handoff-2`, the departure record was retrieved and the logistics record was missed. Recall@5 fell from 1.0000 to (39 + 0.5) / 40 = .9875. The separate QA check still passed 16/16 answerable questions.

The transfer replay has 18 strictly time-localized questions. Its first hit found the correct video for 18/18, with a median start error of 0.0 s and a mean of .0417 s. The 16 strictly timed questions in the synthetic replay all use grid-aligned boundaries. The additional eight mixed-media probes also accept a still image, so a correct image can contribute zero to top-one temporal overlap.

Both suites are small, procedural and now visible to developers. They can expose software regressions. They cannot establish performance on speech, arbitrary videos, real multilingual questions or a customer's corpus.

### Related evaluations

For image–caption matching, see the [Flickr8k protocol](vision.md). For the optional cross-encoder and its model identity, see [text reranking](rerank.md). Both require additional local data or weights.

## Scoring rules

- One authorized index is shared by serving modes. The order of files, questions and modes per question is shuffled deterministically with seed 42. The independent in-memory Okapi BM25 implementation uses extracted text with Unicode terms, CJK singles and bigrams, `k1=1.2`, `b=.75`. It does not synthesize visual descriptions. BM25 and lexical modes skip media-only inputs. **Compare modes only on shared probes** using the paired section, as overall denominators differ.
- Synthetic ranking counts the first K evidence chunks. Correct document identity, an exact page if specified, and temporal intersection over union ≥ .50 when annotated are required. Entire-file hits cannot substitute for the requested time. Only temporal targets contribute to the temporal overlap measures in protocol 2. Historical protocol 1 did not report precision and its mixed static/temporal overlap fields were excluded from the archived development summary.
- For queries with only timed targets, `timed_document@1` measures finding the right document with a start time and `within_3s@1` counts starts within three seconds. Both include misses as failures. The median start error is conditional on the top-ranked result locating the correct document. Always report coverage alongside this error. The time overlap metric additionally penalizes imprecise end times.
- External retrieval uses up to `min(5K,100)` ranked chunks and collapses repeated document IDs in rank order. Each relevant item earns credit at most once. Hit@1 is success on the first result. Recall@K is the fraction of required targets recovered. All@K requires every target, MRR@K uses the rank of the first match, and nDCG uses linear grades with log-base-two discounts and a perfect-order denominator. Unjudged items score zero.
- Means are macro-averages over applicable probes. Paired intervals use 1,000 deterministic query-level percentile bootstrap samples by default. Related queries often share content, so intervals are descriptive and can understate correlated errors. Rounding can cause small differences.
- QA runs through `kb.answer` separately, with default retrieval. Returned citations must resolve through `kb.evidence` with matching locations. Fact matching checks normalized reference strings. The stricter score also requires grounding, every target and no spurious or duplicate citations. Abstention checks `grounded=false` and zero citations on unanswerable items. These are automatic proxies. They do not detect every contradiction or verify complete logical entailment. For a real deployment, reserve unseen material and have people independently judge answer quality and access boundaries.

## 中文复测提示

运行上面的命令即可在独立临时库中评测。公开数据需要按各自许可在本地准备，仓库不含数据集原件。文档按去重后的文件评分，生成样本还要求对应页码或满足时间交并比。纯媒体查询不参与全文检索的均分，请比较报告里相同问题的配对结果。开发集及迁移集已用于诊断和优化，复测高分不能推断为公开排行榜第一。SciFact 衡量文本检索，ESC-50 在这里测同类声音检索，两者都不能单独证明整套知识库的问答水平。
