# MOSAIC offline memory challenge

[MOSAIC](https://github.com/HKUST-KnowComp/MOSAIC/tree/9d3efe84290b0b7869cac653cdb5bc35e10b7d78) tests questions about earlier conversations containing text, audio, images and video. The pinned [question manifest](https://github.com/HKUST-KnowComp/MOSAIC/blob/9d3efe84290b0b7869cac653cdb5bc35e10b7d78/evaluation/manifests/canonical_qids.json) covers 70 personas, 784 answerable questions and 139 that require refusal. The [paper](https://arxiv.org/abs/2610.29249) distinguishes storing evidence, finding it, delivering it to a reader and actually using it.

`python -m benchmarks.mosaic` measures **retrieval, cited extraction and abstention separately** with local files and the built-in answerer. No data downloads or model API calls occur during evaluation. These diagnostics do not implement the official judge.

## Prepare data you can use

The [pinned Hugging Face release](https://huggingface.co/datasets/gzone0111/MOSAIC/tree/c4567178d7430d87484db1ab207f5c8aaa26199a) was publicly accessible without a gate. I found no explicit license in the dataset card or the linked evaluation repository at the pinned revisions. Check usage and redistribution rights with the maintainers for your intended use. OmniMind includes no MOSAIC conversations, media, predictions or upstream evaluator code.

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

The runner starts a fresh index for each question. Only the corresponding `haystack_sessions` become searchable. Templates, answer labels, generation prompts, persona fields, fact annotations and upstream filenames stay out of the index. Session timestamps are included. The query is the released `question` without additional instructions or date fields. The filtered files determine question membership. For example, the caption and omni files for `0083bb89` each have 14 items, while the filtered file has 13. Overlay alignment uses question ID, session ID, message order, role, content and media path. Mismatches fail the run.

- **Session recall@k** averages the fraction of each answerable question’s `answer_session_ids` found in the top *k* search chunks. Repeated chunks from one session consume slots. **All sessions@k** is the fraction of answerable questions retrieving every required session.
- **Citation session recall** uses the sessions cited by `KnowledgeBase.answer` instead. The reader has its own candidate pool and ranking. The same *k* sets its maximum answer evidence budget. Citing the right session does not establish that the quoted passage supports a claim.
- **Alias with gold citation** counts an answerable question if the response contains the reference or an accepted alias as a complete span and cites every required session. Matching removes generated citation numbers, normalizes Unicode, whitespace and case, and checks word boundaries. This proxy can miss correct paraphrases and can match incidental phrases.
- **False abstention** uses all answerable questions as its denominator. **Correct abstention** uses all unanswerable questions. An abstention requires an ungrounded response with no citations. A zero-sized group only reports its count.

Use `--trace work/mosaic-trace.jsonl` for private error analysis. The optional file must be new. Each row includes a question ID, answer, abstention flag, retrieved chunks and ordered citation locators. Join on question and session ID. The zero-based `message_index` locates a native attachment, or is null for the session transcript. `pos` indexes the extracted chunk within that source. Audio and video can also carry time bounds in seconds. Keep traces private as answers can quote conversations.

`canonical_id_set` compares a hash of sorted question IDs joined by LF without a trailing newline against the upstream manifest. This checks ID coverage only. It does not authenticate data content or establish a leaderboard score.

## Development pilot and independent check

The 13 questions for `0083bb89` served as development data. To check the changed reader, we set aside a different persona before tuning and withheld its questions and scores from the reader developer. Both samples come from the same public release. This convenience sample is too small for a leaderboard comparison. The local baseline used `local-v2`, exact search, no OCR or ASR, no reranker, one answer hop and *k* = 5.

**Input quality warning.** In the development sample one of 137 attachment occurrences in the upstream `omni` representation had a `textualized` string equal to its source `generation_prompt` after trimming whitespace. We kept the supplied representation unchanged and report it separately. This potential leakage makes it particularly unsuitable for inferring image comprehension. A literal string check cannot exclude other leakage. The pilot did not run original MOSAIC media. The test suite exercises native ingestion using a generated fixture.

### Official evaluation still required

The [upstream submission procedure](https://github.com/HKUST-KnowComp/MOSAIC/tree/9d3efe84290b0b7869cac653cdb5bc35e10b7d78#readme) specifies full predictions, a resolved credential-free configuration, aggregate results and raw outputs of the [official judge](https://github.com/HKUST-KnowComp/MOSAIC/blob/9d3efe84290b0b7869cac653cdb5bc35e10b7d78/evaluation/judge/eval_judge.py) using `qwen/qwen3.7-plus` at temperature zero with thinking disabled. It also uses its own refusal protocol. Neither the local alias check nor the grounded flag can replace those scores. The local traces use an independent schema. No predictions were submitted to a judge or public leaderboard.
