# Text-to-audio retrieval in English and Chinese

We ask for a sound in ordinary language and rank recordings from ESC-50. The original English class prompts remain a regression check. We fixed 50 new English descriptions and 50 new Chinese descriptions before computing any scores for them. Both sets cover the same 50 known categories. The candidate recordings had been used in earlier evaluations.

## Results

On the 100 new descriptions, **Gemma + CLAP with local translation ranked a matching file first 94 times**. Most of the improvement over CLAP alone came from translating Chinese queries. The [aggregate results](../benchmarks/results/audio-scenes.json) give all five metrics for every panel. MT denotes local Chinese-to-English translation on the CLAP branch.

| System | Hit@1 | Precision@10 | Recall@10 | MRR@10 | nDCG@10 |
| --- | ---: | ---: | ---: | ---: | ---: |
| EmbeddingGemma 2 | .3300 | .3060 | .0956 | .4568 | .3127 |
| CLAP | .5000 | .4930 | .1541 | .5161 | .4944 |
| CLAP + MT | .9300 | .9100 | .2844 | .9567 | .9130 |
| Gemma + CLAP + MT, shortlist | .9400 | .9180 | .2869 | .9650 | .9210 |
| Gemma + CLAP + MT, exhaustive | .9400 | .9180 | .2869 | .9650 | .9210 |

The [paired class bootstrap](../benchmarks/results/audio-scenes-paired.json) gives an nDCG@10 difference of +.6083 (95% interval +.5135 to +.6989) for exhaustive fusion over Gemma. Against CLAP + MT, the difference is +.0081 (+.0021 to +.0148). The corresponding Hit@1 difference of +.0100 has an interval of −.0200 to +.0500. One additional first-place match is weak evidence of a top-one advantage.

### Per-language results and v0.1 regression

Each cell gives **first-place matches out of 50** and **nDCG@10**. The 50 class prompts use the original v0.1 protocol. The original CUDA run and current CPU replay have slightly different ranks. Use the CPU replay for paired comparisons because all other query encoders in this run also ran on CPU.

| System | English scenes | Chinese scenes | Original English class prompts |
| --- | ---: | ---: | ---: |
| [v0.1 local features](../benchmarks/results/esc50-text.json) | — | — | 0 / .0000 |
| [v0.1 Gemma, CUDA queries](../benchmarks/results/esc50-text-gemma.json) | — | — | 17 / .2705 |
| Gemma, CPU queries | 20 / .3356 | 13 / .2898 | 17 / .2727 |
| CLAP | 48 / .9596 | 2 / .0291 | 45 / .8873 |
| CLAP + MT | 48 / .9596 | 45 / .8663 | 45 / .8873 |
| Gemma + CLAP + MT, exhaustive | 49 / .9610 | 45 / .8811 | 46 / .8985 |

Translation raised Chinese nDCG@10 by .8372 (interval +.7655 to +.9019). All 100 English rankings stayed unchanged when translation was enabled on CLAP. Adding Gemma to CLAP + MT raised Chinese nDCG@10 by .0148 (+.0036 to +.0279). For English, the smaller change of +.0014 (−.0029 to +.0059) remains inconclusive.

The six first-place misses on natural descriptions illustrate both acoustic confusion and label ambiguity. The English query for insects returned a cricket, which ESC-50 treats as a separate category. Chinese requests for a car horn, frog, airplane, engine and cow returned a helicopter, crickets, wind, a washing machine and sheep respectively. This evaluation measures class agreement. It does not establish free-form caption matching, compositional reasoning, performance on unseen recordings or a public leaderboard position. We cannot exclude overlap between public materials and model training data.

## Protocol

Use the [pinned ESC-50 release by Karol J. Piczak](https://github.com/karolpiczak/ESC-50/tree/33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6) under its terms. The [original evaluation](evaluation.md#environmental-sounds) explains the split and license. Download recordings separately. The repository includes only our [queries and scoring code](../benchmarks/audio_queries.py) and aggregate results for this task.

* The original adapter holds out fold 1. Those 400 waveforms are read for the index fingerprint. Folds 2–5 supply 1,600 candidates, 32 per class. All systems search the same 1,846 segments. Filenames and titles are opaque hashes. There are no transcripts, captions, tags or candidate labels.
* Each query has 32 relevant recordings based on the official class. A short scene supplies context for the sound. We ignore incidental details such as location and time of day when assigning relevance. The two languages were written separately, so a score gap between them can also reflect differences in phrasing. There is one description per language per class.
* The original 50 prompts use `the sound of {category}` with underscores converted to spaces. The old fingerprints and ground truth are preserved. The new protocol keeps all three panels separate. No per-query tuning, prompt ensemble, class dictionary or generative judge is used.
* We request 50 hits from `kb.search(mode="hybrid")` with exact vector search and reranking disabled. We retain the highest-ranked occurrence of each document and score the first ten distinct results. Missing ranks receive zero. The 32 positives cap Recall@10 at .3125. Hit@1, Precision@10, MRR@10 and nDCG@10 can reach 1.
* **Primary outcome** is mean nDCG@10 on the two natural-language panels. We average each class's two language scores first, then average the 50 classes. The original 50 prompts do not enter this outcome. Bootstrap intervals use paired draws of 50 classes with replacement, 10,000 replicates, seed 42 and the 2.5th and 97.5th percentiles. The two prompts of each class stay together in every draw. The intervals describe variability across classes, without a correction for multiple secondary metrics.

### Frozen SHA-256 fingerprints

The scene hash covers UTF-8 JSON rows in source order with compact separators. The index hash also covers held-out waveform queries for compatibility with the original benchmark. Each panel and the full run include the actual candidate bytes, query text and target IDs. These hashes are checked before opening a model.

| Scope | SHA-256 |
| --- | --- |
| 50 class keys and 100 new descriptions | `aa8b319d8c94a4cdf28291343d9560caca3151ec89c1a42959078239dc100346` |
| Original index | `9e104ba4b2f53be8c7318290d8f96f047d737a7a65e4e70e9c3dec84de8ef5d1` |
| Original class prompts | `129cc028be70dc9daaaeed86780e53bcd73b633e655935a9fa8f62c53764520d` |
| English scenes | `1cc2804ce8b4d66d424832d3b23a6acca3994b1dfbac6a1d0df988d6cd8508b3` |
| Chinese scenes | `737b7cd30e6cfe5181f87d35d94482187de53f4b02f606ff1dafbc19985bbd1e` |
| All 150 probes | `f664a7306658b55964992f7ba41d91e73251c37dbe4eaa8ead8eda41fa83d1e0` |

## Experimental conditions

We reused the v0.1 Gemma candidate embeddings (RTX 4090, CUDA BF16). The separate CLAP index used FP32 on that GPU in batches of eight. Both used torch 2.12.1+cu130 and Transformers 5.27.1. Each CLAP window was decoded to 16 kHz mono, resampled to 48 kHz and padded with the model's repeat-and-pad setting. All windows fit the 10-second input length. The original pinned CLAP weights were converted locally to safetensors.

We issued queries on CPU with Python 3.12.10, torch 2.15.0+cpu, Transformers 5.27.1, NumPy 2.5.5 and SciPy 1.18.1. Gemma used BF16 and CLAP used FP32. We reused the 150 unmodified Gemma query vectors in the joint run to limit peak memory. A regular replay recomputes them. The optional Chinese-to-English translator ran locally with ONNX Runtime 1.32.0 and SentencePiece 0.2.1. It sees only the query. CLAP receives text without an extra prefix. Gemma always receives the original language.

The audio channel has three modes. With `off`, Gemma supplies the scores. With `clap`, the specialist supplies the scores. With `hybrid`, the audio score combines 30% Gemma and 70% CLAP, after clipping each cosine similarity to the interval [0, 1]. Query caching and shared hardware make latency comparisons unsuitable here.

In the first frozen fusion run, each model nominated up to 250 segments and both models scored their union. Code review identified a risk of missing segments that ranked moderately well with both models. We retained this run as `joint-mt` and repeated it with exhaustive fusion of all 1,846 segments as `joint-exact`. Queries, weights, candidate files and the 50-hit limit remained fixed. Both scoring rules were specified before unsealing results for these descriptions.

**Verification.** Shortlist and exhaustive fusion returned identical ordered top-ten document IDs for all 150 queries. This equivalence applies to this corpus and cutoff only. We independently recalculated all five metrics from the original metadata and all 750 ranked lists. We also reconstructed the Gemma, translated CLAP and both fusion rankings from stored vectors and query embeddings in FP32. All 600 ordered lists agreed. Repeating the dot products in FP64 affected two near-tied Gemma lists below rank seven (score gaps under 0.00000008). The three other reconstructed systems were unchanged.

## Reproduce

Start in a dedicated benchmark environment with the local [EmbeddingGemma 2](gemma.md) and [Chinese translation](translation.md) models and a local [CLAP snapshot](https://huggingface.co/laion/clap-htsat-unfused/tree/8fa0f1c6d0433df6e97c127f64b2a1d6c0dcda8a). Keep ASR, reranking and optional enrichment disabled. Choose a fresh benchmark directory or reuse the original ESC-50 Gemma index with the same checkpoint and precision. The tenant and collection must match the benchmark runner. The first command verifies the data without starting inference.

```sh
data=/path/to/ESC-50
python -m benchmarks.audio_queries --data "$data"

export OMNIMIND_HOME=work/esc50-gemma OMNIMIND_TENANT=bench OMNIMIND_ANN=exact
export OMNIMIND_ENCODER=gemma OMNIMIND_GEMMA_DTYPE=bfloat16
export OMNIMIND_GEMMA_PATH=/path/to/embeddinggemma-2
export OMNIMIND_CLAP_PATH=/path/to/clap-htsat-unfused

replay() {
    python -m benchmarks.audio_queries --data "$data" --index-dir "$OMNIMIND_HOME" \
        --trace --output "work/audio-$1.json"
}

unset OMNIMIND_TRANSLATION_PATH
export OMNIMIND_AUDIO_MODE=off
replay gemma
export OMNIMIND_AUDIO_MODE=clap
omnimind audio-index --collection benchmark
replay clap
export OMNIMIND_TRANSLATION_PATH=/path/to/opus-mt-zh-en
replay clap-mt
export OMNIMIND_AUDIO_MODE=hybrid
replay joint-exact

python -m benchmarks.audio_queries --report work/audio-joint-exact.json
python -m benchmarks.audio_queries --report work/audio-joint-exact.json \
    --reference work/audio-clap-mt.json
```

Use `--output` with `--report` to save aggregate results. Keep `--trace` files local. The general benchmark comparator resamples individual queries, so use the class-aware `--reference` option here.
