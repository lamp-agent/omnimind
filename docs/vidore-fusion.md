# Combining passage, full-page and visual rankings

[How to use PDF page search](pages.md) · [ViDoRe V3 data and scoring](vidore.md) · [Effect of the text reranker](vidore-reranked.md)

## What we measured

This experiment uses ViDoRe V3's original page images, Markdown, document membership and English questions. The [ranking function](../src/omnimind/page_fusion.py) also runs in OmniMind's PDF page search. The two paths have different inputs. ViDoRe provides the text and full-resolution images, and the [passage baseline](vidore-lexical.md) models each page as a separate anonymous Markdown file. An uploaded PDF supplies its own parsed text, optional OCR, JPEG page previews and a single configured catalog encoder. These results measure retrieval on the supplied representations. They do not measure PDF parsing, OCR, generated answers, Chinese questions or citation quality.

We used HR as a **development set**. The 318 questions and 1,110 pages were used to compare choices. The [aggregate report](../benchmarks/results/vidore-fusion-hr.json) includes every component in the final comparison. Scores are arithmetic means over all English questions.

| Method | nDCG@10 | Recall@10 | P@1 |
| --- | ---: | ---: | ---: |
| Hybrid passages | 0.492491 | 0.540668 | 0.471698 |
| Whole-page BM25 | 0.484404 | 0.544546 | 0.452830 |
| Equal image and text mean | 0.533678 | 0.593559 | 0.518868 |
| RRF of all three signals | 0.578063 | 0.632290 | 0.540881 |
| RRF plus document support | 0.587006 | 0.644642 | 0.540881 |

The combined method gained 0.05333 nDCG@10 compared with the equal mean of image and text cosines. The 95% paired bootstrap interval was [+0.02457, +0.08211]. It improved 169 questions, hurt 96 and tied on 53. We grouped questions by identical sets of positive page IDs and grades, giving 312 groups. We resampled groups 5,000 times with seed 20261213. The intervals are descriptive. They do not account for method selection, multiple comparisons or possible dependence between questions from the same source.

The document bonus uses additional source metadata. Use the three-way RRF row for a comparison without those extra inputs. Neither run was submitted to a leaderboard. The experiment breaks equal cosine scores by numeric page ID and takes the first 100 entries. The catalog uses insertion order for ties and skips image–text means at or below 0.00001. All 31,800 top-100 image–text scores for HR exceeded 0.5752, so the cutoff had no effect. The product also uses its configured passage encoder and tokenizer, which can differ from the two benchmark components.

## Transfer to Finance EN

We kept the method selected on HR and used all 309 English questions and 2,942 pages of [Finance EN](vidore.md). Six documents supply the pages. We recorded both sets of fused rankings, with and without [passage reranking](vidore-reranked.md), before the scoring commands read any relevance judgments. The [Finance report](../benchmarks/results/vidore-fusion-finance-en.json) covers 1,461 positive query–page pairs in the English split through the original scorer. The [text evaluation](vidore-lexical.md) includes the pair counts.

| Method | nDCG@10 | Recall@10 | P@1 |
| --- | ---: | ---: | ---: |
| Hybrid passages | 0.485608 | 0.542690 | 0.508091 |
| Whole-page BM25 | 0.528360 | 0.582326 | 0.530744 |
| Equal image and text mean | 0.563349 | 0.620261 | 0.556634 |
| RRF of all three signals | 0.608212 | 0.657610 | 0.611650 |
| RRF plus document support | **0.624345** | **0.679844** | **0.631068** |

With document support, the gain over the equal image and text mean was **+0.06100** nDCG@10. The paired interval was [+0.03514, +0.08853], using 299 groups, 5,000 draws and the same seed as on HR. This method won on 151 questions, lost on 96 and tied on 62. Omitting the source metadata reduced the score to 0.608212. Each of the five rankings was cross-checked against TREC. The maximum per-query metric discrepancy was below 4 × 10⁻¹⁶. The resampling procedure groups matching judgments. It cannot capture every dependency within the six underlying documents.

For a repeat, replace `hr` with `finance_en` in the paths below, keeping all retrieval settings fixed. Since judgments have now been used for scoring, any further changes based on these results require another independent domain for evaluation.

## Ranking rule

1. Keep up to 100 distinct pages from each signal, in this order. Use the highest-scoring [hybrid passage](vidore-lexical.md) on each page, then whole-page BM25, then the [equal mean](vidore-gemma.md) of two EmbeddingGemma 2 cosine scores. For the third list only, a missing text vector contributes zero.
2. Each list contributes `1 / (10 + rank)` for an observed page. Ranks start at one. There is no contribution from a missing page. Within each list a page receives at most one vote. Accumulate the contributions one at a time as Python floats in passage, BM25 and image–text order. Only exact ties resolve by first appearance. Keep the returned order when displaying scores rounded to seven decimals.
3. Take the ten leading pages after step 2. Sum their scores separately for each original document. Add 5% of that sum to each candidate page of that document, including the leading pages themselves. No page absent from all three lists can be added. The comparison labelled RRF omits this step.
4. Sort and keep ten. Each score measures rank agreement, with no probabilistic interpretation.

We explored reciprocal-rank constants 10 and 60, different combinations of passage and page retrieval, and bonuses for nearby pages or pages sharing a document. For example, with the three final signals and a rank constant of 10, a distance-weighted bonus of 0.10 for neighboring pages scored 0.57737. A larger bonus of 0.40 scored 0.55562. We discarded neighbor propagation. A 0.05 document weight scored 0.58701 compared with 0.58306 at 0.10. These choices used HR judgments and are exploratory.

## Reproduction

Use the [pinned files](vidore.md) and create the two private run directories using the [text](vidore-lexical.md) and [Gemma](vidore-gemma.md) instructions. Use the same data directory for both. The lexical directory needs the whole-page and hybrid ranking files. The visual directory needs the complete matrix and its manifest. Use a new output path for each rank run. No model is required to combine completed runs.

~~~sh
python -m benchmarks.vidore_fusion rank work/vidore/hr work/fusion-hr --lexical work/vidore-runs/hr --gemma work/vidore/hr-gemma
python -m benchmarks.vidore_fusion score work/vidore/hr work/fusion-hr --verify-trec
~~~

The optional TREC cross-check uses `pytrec-eval-terrier==0.5.11`. The rank command validates the upstream prediction checksums and population and writes a private ordered list before opening any judgments. The score command checks the frozen file and reports aggregates. The comparison target for the Finance EN experiment was the same equal image and text mean. We fixed the signals, source weight, rank constant, candidate depth, language and primary metric before evaluating that domain.

Keep individual rankings, page images, derived text, model artifacts and matrices outside the public repository. See [data terms and published comparisons](vidore.md#published-pipeline-comparisons).
