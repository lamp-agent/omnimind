# From photo files to Chinese catalog search

[Original XM3600 test and external references](xm3600-zh.md) · [Catalog report](../benchmarks/results/xm3600-zh-catalog.json) · [RGB comparison](../benchmarks/results/xm3600-zh-rgb.json) · [Query adjustment report](../benchmarks/results/xm3600-zh-gallery.json)

## What survives ingestion

We kept all 3,600 images, 7,174 Chinese descriptions and assignments unchanged. The full catalog comparison followed the raw encoder experiment. Its main metric is the difference between the hybrid catalog's nDCG@10 and that of exhaustive search over original image embeddings.

| Method | nDCG@10 | Recall@1 | Recall@5 | Recall@10 |
| --- | ---: | ---: | ---: | ---: |
| Raw images, exact cosine | 0.81326 | 0.69222 | 0.88528 | 0.93170 |
| Re-encoded JPEG, exact cosine | 0.80846 | 0.68316 | 0.88249 | 0.93044 |
| Ingest and hybrid search, default JPEG | 0.80846 | 0.68316 | 0.88249 | 0.93044 |
| Ingest and hybrid search, optional RGB | 0.81326 | 0.69222 | 0.88528 | 0.93170 |

The default catalog lost 0.00480 nDCG@10 relative to original photos, with a 95% paired interval of [−0.00672, −0.00285]. It improved on 337 descriptions, regressed on 439 and tied on 6,398. First-place matches fell from 4,966 to 4,901. Only one ordered top ten differed between exact search on the new JPEGs and the hybrid catalog. The four averages agreed to five decimals. On this data the measurable loss occurs before catalog ranking.

The [extraction step](../benchmarks/xm3600_ingest.py) uses the same image reader as production. The reader bounds the longer edge at 1,280 pixels, handles EXIF orientation, converts to RGB and writes a JPEG at quality 90. All 3,600 input JPEGs in this run fit within the edge limit and needed no EXIF rotation. All 3,600 had different bytes after processing. All extracted images remained distinct by both file and RGB content.

The original experiment used OmniMind 0.6.0. The JPEG comparison used 0.8.0, with identical Gemma encoder code, model snapshot, BF16 precision and batching policy. We re-encoded all processed photos and reused the original text vectors. The [catalog replay](../benchmarks/xm3600_catalog.py) ingests each original file with `KnowledgeBase.ingest` into one shared temporary collection with unique opaque source keys, neutral titles and no enrichment. Each encoder call must match the extracted file digest or the expected trimmed question at that position. The replay substitutes previously computed vectors for neural inference. Normal vector normalization, storage, authorization, hybrid search and result ordering go through the product. The reader calls `KnowledgeBase.search` for each text description, requesting ten image hits. There is no approximate index or reranker. Without OCR, captions or meaningful titles the hybrid route falls back to cosine scoring. This test isolates the image path in a single collection. It does not measure live HTTP inference, server throughput, OCR, the +signal configuration, page search or generated answers.

## What changed in 0.9.0

After seeing the JPEG loss we added an [optional RGB path](gemma.md#photo-input) and reran both catalog variants. Both read the same original JPEGs. One sent the usual preview to Gemma. The other sent a lossless in-memory raster from the same processing step. The RGB replay checked the dimensions and every decoded pixel against the corresponding original using Gemma's own decoder before reusing its vector. It would fail for any image whose size or content changed during normalization. In both libraries, every stored preview matched the 0.8.0 JPEG digest. The default library also reproduced its entire previously recorded ranking.

RGB recovered 65 first-place matches on net. Its nDCG@10 was 0.00480 higher than the default, with a 95% paired bootstrap interval of [+0.00285, +0.00672]. nDCG@10 improved for 439 queries, regressed for 337 and tied for 6,398. One top-ten order differed between the RGB catalog and original matrix search. Their four metrics matched to five decimals. This was a follow-up to the original experiment on the same set. It gives no estimate for oversized, rotated or transparent images, private screenshots or other languages. JPEG remains the default. Reimporting an existing file with the new setting creates a revision. Earlier citations keep their original targets.

## A query adjustment we did not enable

Photos that happen to resemble many unrelated descriptions can dominate a ranking. We tested whether removing part of the average gallery vector helps. The [experiment](../benchmarks/gallery.py) uses the original encoder inputs so that JPEG conversion cannot affect this comparison. It estimates the mean from the gallery images alone. It never uses other questions to modify the current question. It normalizes the affected vectors after subtraction and retains signed cosine scores.

| Adjustment on original inputs | nDCG@10 | Recall@1 | Recall@5 | Recall@10 |
| --- | ---: | ---: | ---: | ---: |
| No adjustment | 0.81326 | 0.69222 | 0.88528 | 0.93170 |
| Remove half the mean from the query, primary | 0.80719 | 0.68093 | 0.88180 | 0.93253 |
| Remove one quarter from the query | 0.81622 | 0.69250 | 0.89030 | 0.93783 |
| Remove half from both sides | 0.81629 | 0.69306 | 0.88918 | 0.93755 |

The primary change cost 0.00607 nDCG@10, with a 95% paired bootstrap interval of [−0.00948, −0.00254]. Scores improved for 647 descriptions, fell for 843 and tied for 5,684. We retained the original search. The two other variants were diagnostic. Their higher values need independent validation. A [separate English test](gallery-transfer.md) found no reliable gain from the two-sided adjustment. Both this experiment and the catalog comparison resample 3,600 whole photographs with replacement, keeping all corresponding caption slots in each of 5,000 draws with seed 20261213.

## Reproduce

First run the [raw image evaluation](xm3600-zh.md#reproduction), preserving the validated shard, vectors and seal in the same private folder. Keep the same source files, line endings, Pillow build, model and computational settings throughout the run. Use a new folder for the catalog output. No separate model is needed for either scoring command.

~~~sh
python -m benchmarks.gallery rank --seal work/xm3600-zh/center.json
python -m benchmarks.gallery score --seal work/xm3600-zh/center.json
python -m benchmarks.xm3600_ingest --root work/xm3600-zh
python -m benchmarks.xm3600_catalog rank --out work/xm3600-zh/catalog
python -m benchmarks.xm3600_catalog score --out work/xm3600-zh/catalog
python -m benchmarks.xm3600_catalog rank --compare-rgb --out work/xm3600-zh/rgb
python -m benchmarks.xm3600_catalog score --compare-rgb --out work/xm3600-zh/rgb
~~~

Both experiments freeze ranking digests before computing metrics and cross-check every scoring run against TREC. Read the [dataset attribution and terms](xm3600-zh.md#attribution-and-publication) before use. Only aggregate reports are published. Inputs, vectors, individual orders and the catalog remain local.

## 中文摘要

对同一批 3,600 张照片和 7,174 条中文描述，原图精确检索的 nDCG@10 为 0.81326。用默认入库流程生成的 JPEG 重新编码后，精确检索与实际资料库混合检索均为 0.80846。首位命中从 4,966 条降至 4,901 条。两种 JPEG 排名仅有一条前十顺序不同。比较使用逐项核对过的真实向量，逐张入库、逐条查询。没有启用 OCR、标题提示、近似索引和重排，也没有测量在线推理速度。

0.9.0 提供 [RGB 图片输入](local.md)。在两座全新临时库逐张入库，默认模式复现了此前的全部排名。RGB 模式在复用向量前逐张核对解码尺寸和像素，另核对了两座库的全部 JPEG 预览。首位命中净增 65 条，nDCG@10 恢复到 0.81326。439 条描述的得分提高，337 条下降，6,398 条持平。改动源于这批数据上观察到的损失，效果仍需在其他图库验证。

另一组独立对照用图库均值校正原始图像检索。预先选定的方法使 nDCG@10 从 0.81326 降至 0.80719，因此没有在产品中启用。其他两个实验配置的分数略高，仍需新数据验证。
