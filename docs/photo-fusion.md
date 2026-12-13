# A fixed test of two encoders for Chinese photo search

This protocol is fixed before measuring either local E5 or the ensemble. The previous Gemma run and the [published comparison](xm3600-zh.md) are known. The question is whether averaging two complete rankings' underlying scores justifies operating both encoders on this task.

Use the same pinned Chinese XM3600 test rows and checksums, with all 7,174 queries and 3,600 original RGB images. Reuse the sealed 768-dimensional Gemma vectors. Use [E5-Omni-7B](https://huggingface.co/Haon-Chen/e5-omni-7B/tree/e7679b8ddcc20bf351811bedbca38e9cfee334d6) in BF16 with its sentence-transformers prompt, the original Chinese caption after `Query: `, one image placeholder for each image document, dynamic resolution and the final attended token (3,584 dimensions). Normalize each representation separately. Do not use any label, language translation, text extracted from photos, cross-encoder or gallery feedback for ranking.

[Compute](../benchmarks/photo_fusion.py) signed float32 cosine scores over the entire gallery for each encoder. Average them with equal weights before taking the top ten, breaking ties by descending document ID. Seal all three rankings before calculating effectiveness. Cross-check nDCG@10 and Recall@1/5/10 with TREC. Report the full comparison even if the ensemble loses.

The primary metric is query-mean nDCG@10. Resample photos with all their captions together, using 5,000 paired bootstrap draws and seed 20261213. For each of the two ensemble comparisons, require a point gain of at least 0.005 and a positive lower limit of the two-sided 97.5% percentile interval (Bonferroni, family alpha 0.05) to recommend the additional encoder for quality. The E5 versus Gemma comparison is exploratory, with a 95% interval. Recall is descriptive. No weight search or second attempt on these test labels will count as a confirmatory result.

External scores provide context only. This experiment cannot establish a global ranking across languages, audio, video, mixed-source answers or deployed search. Training overlap with the public test data is unknown.
