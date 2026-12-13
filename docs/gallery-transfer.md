# Does centering transfer to English image retrieval?

The primary test in [Chinese](xm3600-catalog.md) lost accuracy when we subtracted half the image mean from each query. An exploratory variant subtracting the same offset from both sides did better there. The [transfer experiment](../benchmarks/gallery_transfer.py) compares that second variant with the unmodified cosine ranking on a different gallery. This protocol fixes the choice before examining centered rankings on Flickr8k. We had already evaluated conventional retrieval on this collection using the [JPEG preview path](vision.md). Its existing measurements do not use the same preprocessing.

## Results

The [comparison fixed before this run](https://github.com/lamp-agent/omnimind/blob/53fca35adfd061e60ba51ecd44cab7ca4136fc3b/docs/gallery-transfer.md) did not show a reliable benefit. The [aggregate report](../benchmarks/results/flickr8k-gallery-transfer.json) contains the full method definition, software versions and ranking digests.

| Input adjustment | nDCG@10 | Recall@1 | Recall@5 | Recall@10 |
| --- | ---: | ---: | ---: | ---: |
| Cosine, no change | 0.90573 | 0.82200 | 0.95760 | 0.98400 |
| Subtract half the mean from query and image, primary | 0.90589 | 0.82140 | 0.95820 | 0.98440 |
| Subtract one quarter from query | 0.90602 | 0.82160 | 0.95780 | 0.98460 |
| Subtract half from query | 0.90372 | 0.81720 | 0.95720 | 0.98360 |

The primary improvement was 0.00015 nDCG@10 from unrounded scores. Its paired 95% interval was [−0.00117, +0.00152]. Mean gain across each photograph's five questions rose for 104 photographs, fell for 103 and tied for 793. First-place matches fell from 4,110 to 4,107. None of the recall intervals excluded zero. No query had a cutoff tie in any of the four runs. We kept the original ranking and did not promote either diagnostic variant.

## 中文摘要

用 5,000 条英文描述检索 1,000 张原始照片。预先选定的方法在图片和问题两侧各减去图库平均向量的一半，再做归一化。nDCG@10 从 0.90573 变为 0.90589，首位命中从 4,110 次降为 4,107 次。主指标和三项召回率的差值区间均包含零，现有证据不足以启用这项改动。这次只比较原始照片向量的排序，未复测上传、OCR 和图片预览的影响。

## Frozen design

- Keep the 1,000 original JPEGs and all 5,000 English descriptions in the [pinned Flickr8k test split](https://huggingface.co/datasets/jxie/flickr8k/tree/56f58c967835f7c508d684f36bd7897cca9d7634/data). Keep repeated descriptions in their original annotation slots.
- Use the same local EmbeddingGemma 2 snapshot, BF16 precision, query prefix and batch settings as in [XM3600](xm3600-zh.md). Do not enrich, resize or recompress images before handing them to the encoder.
- Use all unit-normalized image vectors to estimate the mean. Do not use query statistics or judgments. Compare the unchanged embeddings with `both_half`, subtracting half the image mean from both sides and normalizing again. Two additional query-only offsets are descriptive.
- Rank every photo by exact signed cosine. Freeze the ordered top-ten lists by digest before scoring. Reconstruct and check the digests on scoring. Compare per-description metrics with TREC.
- Primary outcome is the mean difference in nDCG@10. Report a 95% paired bootstrap interval from 5,000 draws of 1,000 photographs with replacement, keeping all five descriptions for each photo. Seed 20261213. Report Recall@1, @5 and @10 separately. Treat the change as supported on this dataset only if the primary interval is above zero.

This test isolates ranking over original photographs. It cannot establish a change in Chinese results, a full-catalog gain or interactive latency. The default search still uses unmodified vectors.

## Run offline

Read the [data terms and setup](vision.md) and [model and scoring requirements](xm3600-zh.md#reproduction). The evaluator does not download data or model files. Use the verified shard at `work/vision/flickr8k-test.parquet`. Set the path to the model and select its device as described in [local Gemma setup](gemma.md).

~~~sh
python -m benchmarks.gallery_transfer audit
python -m benchmarks.gallery_transfer encode
python -m benchmarks.gallery_transfer rank
python -m benchmarks.gallery_transfer score
~~~

Private results and resumable checkpoints go to `work/gallery-transfer`. Keep them local. Stop after the current block by creating a file named `pause` in that folder, then remove that file before resuming with the same input, source and runtime. For a different experiment use a new `--root`.
