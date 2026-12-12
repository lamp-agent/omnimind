# MOSAIC offline memory challenge

[MOSAIC](https://github.com/HKUST-KnowComp/MOSAIC/tree/9d3efe84290b0b7869cac653cdb5bc35e10b7d78) tests questions about earlier conversations containing text, audio, images and video. The pinned [question manifest](https://github.com/HKUST-KnowComp/MOSAIC/blob/9d3efe84290b0b7869cac653cdb5bc35e10b7d78/evaluation/manifests/canonical_qids.json) covers 70 personas, 784 answerable questions and 139 that require refusal. The [paper](https://arxiv.org/abs/2610.29249) distinguishes storing evidence, finding it, delivering it to a reader and actually using it.

`python -m benchmarks.mosaic` measures **retrieval, cited extraction and abstention separately** with local files and the built-in answerer. No data downloads or model API calls occur during evaluation. These diagnostics do not implement the official judge.

## Prepare data you can use

The [pinned Hugging Face release](https://huggingface.co/datasets/gzone0111/MOSAIC/tree/c4567178d7430d87484db1ab207f5c8aaa26199a) was publicly accessible without a gate. The dataset card and linked evaluation repository did not declare an explicit license at the pinned revisions. Check usage and redistribution rights with the maintainers for your intended use. OmniMind includes no MOSAIC conversations, media, predictions or upstream evaluator code.

If you already have the release, pass the directory **containing** `dataset/` as `--root`. For a small reproduction in an empty directory, the following Hugging Face CLI command selects the three annotation files for one persona. The shell commands below work from the OmniMind repository root in a fresh Python environment.

```sh
python -m pip install -e . huggingface_hub
hf download gzone0111/MOSAIC dataset/stage2_human_filtered/stage2_with_media_0083bb89.json dataset/textualized_caption/stage_2_text_based_0083bb89.json dataset/textualized_omni/stage_2_text_based_0083bb89.json --repo-type dataset --revision c4567178d7430d87484db1ab207f5c8aaa26199a --local-dir work/mosaic
python -m benchmarks.mosaic --root work/mosaic --representation text --k 5
python -m benchmarks.mosaic --root work/mosaic --representation caption --k 5
python -m benchmarks.mosaic --root work/mosaic --representation omni --k 5
```

To prepare the full four representations, allow about 10.6 GB for these release files, plus transient space for indexing. Omit the media pattern if you only need the three text inputs.

```sh
hf download gzone0111/MOSAIC --repo-type dataset --revision c4567178d7430d87484db1ab207f5c8aaa26199a --include "dataset/stage2_human_filtered/**" "dataset/textualized_caption/**" "dataset/textualized_omni/**" "dataset/media/**" --local-dir work/mosaic-full
python -m benchmarks.mosaic --root work/mosaic-full --representation native --k 5
```

- `text` indexes timestamps, roles and displayed messages. It omits the attachments.
- `caption` and `omni` additionally index the corresponding upstream `multimodal_content.textualized` strings. Neither setting processes raw media.
- `native` indexes the displayed conversation and each original media file separately. Recorded paths after `clean_output/media/` resolve under `dataset/media/`. Files must exist and match their declared modality. The local reader extracts **text**. A retrieved recording or image can count for session recall even when there is no transcript or OCR to quote. Consider [local OCR and ASR](enrich.md) and record the chosen weights when evaluating richer configurations.

Use a clean environment to repeat the baseline. The runner rejects API-backed encoders, `OMNIMIND_VLM_URL` and `OMNIMIND_ANSWER_URL`. For an alternative local encoder use preinstalled weights. Preserve model versions, reranking settings and the code revision with your result.

## What is measured

The runner starts a fresh index for each question. Only the corresponding `haystack_sessions` become searchable. Session timestamps are included. The adapter skips fields for templates, labels, generation prompts, persona facts and upstream filenames. An upstream textualization can itself contain a prompt, as recorded below. The query is the released `question` without additional instructions or date fields. The filtered files determine question membership. For example, the caption and omni files for `0083bb89` each have 14 items, while the filtered file has 13. Overlay alignment uses question ID, session ID, message order, role, content and media path. Mismatches fail the run.

- **Session recall@k** averages the fraction of each answerable question’s `answer_session_ids` found in the top *k* search chunks. Repeated chunks from one session consume slots. **All sessions@k** is the fraction of answerable questions retrieving every required session.
- **Citation session recall** uses the sessions cited by `KnowledgeBase.answer` instead. The reader has its own candidate pool and ranking. The same *k* sets its maximum answer evidence budget. Citing the right session does not establish that the quoted passage supports a claim.
- **Alias with gold citation** counts an answerable question if the response contains the reference or an accepted alias as a complete span and cites every required session. Matching removes generated citation numbers, normalizes Unicode, whitespace and case, and checks word boundaries. This proxy can miss correct paraphrases and can match incidental phrases.
- **False abstention** uses all answerable questions as its denominator. **Correct abstention** uses all unanswerable questions. An abstention requires an ungrounded response with no citations. A zero-sized group only reports its count.

Use `--trace work/mosaic-trace.jsonl` for private error analysis. The optional file must be new. Each row includes a question ID, answer, abstention flag, retrieved chunks and ordered citation locators. Join on question and session ID. The zero-based `message_index` locates a native attachment, or is null for the session transcript. `pos` indexes the extracted chunk within that source. Audio and video can also carry time bounds in seconds. Keep traces private as answers can quote conversations.

`canonical_id_set` compares a hash of sorted question IDs joined by LF without a trailing newline against the upstream manifest. This checks ID coverage only. It does not authenticate data content or establish a leaderboard score.

## Development pilot and independent check

The 13 questions for `0083bb89` served as development data. To check the changed reader, we set aside a different persona before tuning and withheld its questions and scores from the reader developer. Both samples come from the same public release. This convenience sample is too small for a leaderboard comparison. The local baseline used `local-v2`, exact search, no OCR or ASR, no reranker, one answer hop and *k* = 5.

The holdout contains the 15 questions for `02a3a6f5`. To reproduce it, replace all three instances of `0083bb89` in the small download command with `02a3a6f5`. Use a separate directory such as `work/mosaic-heldout` for both `--local-dir` and `--root`. Do not mix the two sets in the same input directory.

The [baseline](../benchmarks/results/mosaic-baseline.json) and [candidate](../benchmarks/results/mosaic-candidate.json) reports include SHA-256 hashes of the UTF-8, LF-normalized reader and runner source files. Arrows show changes from the baseline to the revised reader. A single value means the metric stayed the same.

| Sample | Input | Session recall@5 | All sessions@5 | Citation recall | Alias + full citation | False abstentions | Correct abstentions |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Development | text | 96.97% | 10/11 | 33.33% → 46.97% | 0/11 | 6/11 → 5/11 | 2/2 |
| Development | caption | 86.36% | 7/11 | 30.30% → 43.94% | 0/11 | 6/11 → 5/11 | 2/2 |
| Development | omni | 86.36% | 7/11 | 39.39% → 53.03% | 0/11 | 5/11 → 4/11 | 2/2 |
| Holdout | text | 92.31% | 10/13 | 38.46% | 1/13 | 7/13 | 1/2 |
| Holdout | caption | 87.18% | 9/13 | 38.46% | 1/13 | 7/13 | 1/2 |
| Holdout | omni | 89.74% | 10/13 | 38.46% | 2/13 | 7/13 | 1/2 |

The reader revision increased citation recall by 13.64 percentage points on the development sample across the three representations. **No measured improvement carried over to the holdout.** On the holdout, retrieval located all labeled sessions in at least 9 of 13 answerable cases per representation, while the reader abstained in 7. Inspect evidence selection, ordering of updates and the quoted answer span before attributing these failures to the retriever. The six rows cover 28 distinct questions, with the same questions repeated across representations.

**Input quality warning.** In the development sample one of 137 attachment occurrences in the upstream `omni` representation had a `textualized` string equal to its source `generation_prompt` after trimming whitespace. We kept the supplied representation unchanged and report it separately. This potential leakage makes it particularly unsuitable for inferring image comprehension. A literal string check cannot exclude other leakage. The pilot did not run original MOSAIC media. The test suite exercises native ingestion using a generated fixture.

## Frozen reader comparison on 895 questions

The reader developers had access to both earlier pilot personas. The second comparison excludes **both** personas before scoring, including the earlier 15-question holdout. It keeps every question from the remaining 68 personas. This leaves 760 answerable and 135 unanswerable questions. All three representations use the same questions, each in its own index. We fixed text as the primary input and report the caption and omni inputs separately. Native MOSAIC media were outside this comparison.

Use `--unseen` on the release layout above. It checks the SHA-256 digest of the sorted, tab-separated source filename, question ID and answerability triples against the pinned manifest before searching. The rows are joined with LF without a trailing newline. The expected digest is `77dae50118b865eb9db837aaa9c18b86cbdb50700b2979d0b03fe70148b48842`. Missing or reassigned items abort the run. The question ID digest alone is `e27188c6abd5122b8be5e835cafade4e659d9f11baf05e1ab97a39a8e7a65b87`.

```sh
python -m benchmarks.mosaic --root work/mosaic-full --unseen --representation text --k 5
python -m benchmarks.mosaic --root work/mosaic-full --unseen --representation caption --k 5
python -m benchmarks.mosaic --root work/mosaic-full --unseen --representation omni --k 5
```

All 204 files for the new personas were verified against their release sizes and Git blob IDs. The gzip and Brotli responses transferred 123.9 MB in about 111 seconds on the test machine, and the private gzip cache occupied 121.9 MB. The three complete annotation directories for 70 personas occupy 447.9 MB uncompressed. The runner reads a local release, and transfer speed is independent of reader performance.

The benchmark replaces each unsupported C0 control character in message content with a single space. This affected 57 characters across 7 questions. No questions were dropped. Each textualized corpus had 80 extra questions outside the filtered inventory. The filtered sample referenced 5,736 audio, 4,179 image and 536 video attachments, counting repeated occurrences. Nine omni strings exactly matched the recorded generation prompt after trimming, compared with zero in caption. This check cannot detect paraphrased prompts or other shortcuts.

### Reading the measurements

For each answerable question, let *G* be the set of gold sessions and *C* the set of cited sessions. Citation F1 is twice the size of their intersection divided by the sum of the two set sizes, including a zero for abstentions. Citation precision averages the fraction of cited sessions in *G* **only when the answer includes citations**. The report gives that denominator as `precision_support`. Mean citation counts and response length are per answerable question, with zero for abstentions. A long response can incidentally contain an alias, so compare these costs as well as coverage.

### Results

The [aggregate reader comparison](../benchmarks/results/mosaic-unseen-895.json) covers 895 distinct questions. Arrows go from v0.1.0 to the frozen context reader. A single value applies to both readers. F1 changes and their paired 95% intervals use percentage points calculated before rounding.

| Input | Retrieval recall@5 | Citation F1 | F1 change [95% interval] | Alias + full citation | False abstentions | Correct abstentions |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| text | 92.92% | 35.00% → 31.13% | -3.86 [-5.26, -2.52] | 11/760 | 416/760 → 456/760 | 102/135 → 106/135 |
| caption | 90.34% | 38.69% → 34.21% | -4.48 [-5.90, -3.14] | 10/760 → 13/760 | 392/760 → 435/760 | 94/135 → 98/135 |
| omni | 88.78% | 39.96% → 35.95% | -4.02 [-5.51, -2.57] | 11/760 → 12/760 | 383/760 → 422/760 | 89/135 → 95/135 |

**Citation F1 fell on all three inputs.** On text, the context reader correctly declined four more unanswerable questions and declined 40 more questions with available answers. Across the text questions, it returned citations on 304 of 760 answerable items, down from 344. Conditional citation precision was 84.38%, compared with 85.11% at baseline. The primary retrieval step still found every gold session in 619 of 760 cases. These results favor retaining the default local reader for this workload. The alias check measures a narrow form of answer coverage and cannot establish official QA accuracy.

### Reproducing the reader-only comparison

Both runs use the same source tree from [OmniMind v0.1.0](https://github.com/lamp-agent/omnimind/tree/81421ced64cd1a6381d72f923d60861b520a126c), with local-v2, exact search, one hop, no reranker and no enrichment. The candidate replaces only `answer.py` and `context_reader.py` in a private copy and sets `OMNIMIND_ANSWER_READER=context`. The report records hashes of both reader files. The probes used by the context reader have their own search budget. The standalone top-five retrieval metric is measured independently of those probes. Every question's top-five session recall and all-sessions indicator were checked for equality across the paired runs.

The comparison used the release predictor with the additional diagnostics above. The current adapter applies the same control-character rule while assembling the transcript. To run it against the old package, start a clean PowerShell session at the repository root. Use fresh output paths. Omit both `--trace` arguments unless you need private traces for the paired interval calculation.

```powershell
git archive --format=zip --output=work/mosaic-v010.zip 81421ced64cd1a6381d72f923d60861b520a126c src/omnimind
python -m zipfile -e work/mosaic-v010.zip work/mosaic-v010
$run = "import sys, runpy; sys.path.insert(0, 'work/mosaic-v010/src'); runpy.run_module('benchmarks.mosaic', run_name='__main__')"
python -c $run --root work/mosaic-full --unseen --representation text --k 5 --trace work/text-reference.jsonl
git archive --format=zip --output=work/mosaic-v020-reader.zip d078b7526ab940580d24fda0475041cbf0963a4b src/omnimind/answer.py src/omnimind/context_reader.py
Expand-Archive -Force work/mosaic-v020-reader.zip work/mosaic-v010
$env:OMNIMIND_ANSWER_READER = "context"
python -c $run --root work/mosaic-full --unseen --representation text --k 5 --trace work/text-candidate.jsonl
Remove-Item Env:OMNIMIND_ANSWER_READER
```

Repeat with `caption` and `omni` using new trace names and fresh extraction directories or run all three inputs before replacing files. Verify LF-normalized SHA-256 hashes against the report if replaying a later checkout.

To reproduce the paired intervals, use two private traces for **the same representation**. The function checks question coverage and uniqueness. It resamples whole personas with replacement, reuses each draw for both readers and recomputes per-question averages within each draw. It uses 10,000 draws from NumPy's default generator seeded with `0x81421CE` and percentile bounds at 2.5% and 97.5%. Metrics with an empty denominator in any draw have no interval. These descriptive intervals do not adjust for multiple comparisons.

```python
from pathlib import Path
from benchmarks.mosaic import compare_traces

changes = compare_traces(
    Path("work/mosaic-full"),
    Path("work/text-reference.jsonl"),
    Path("work/text-candidate.jsonl"),
)
print(changes["candidate_minus_reference"]["citation_session_f1"])
```

## Official evaluation still required

The [upstream submission procedure](https://github.com/HKUST-KnowComp/MOSAIC/tree/9d3efe84290b0b7869cac653cdb5bc35e10b7d78#readme) specifies full predictions, a resolved credential-free configuration, aggregate results and raw outputs of the [official judge](https://github.com/HKUST-KnowComp/MOSAIC/blob/9d3efe84290b0b7869cac653cdb5bc35e10b7d78/evaluation/judge/eval_judge.py) using `qwen/qwen3.7-plus` at temperature zero with thinking disabled. It also uses its own refusal protocol. Neither the local alias check nor the grounded flag can replace those scores. The local traces use an independent schema. No predictions were submitted to a judge or public leaderboard.
