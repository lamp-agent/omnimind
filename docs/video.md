# PE-Video text-to-video retrieval

This small external check asks whether a human-reviewed English caption retrieves the corresponding video. It exercises the public `KnowledgeBase.ingest` and `KnowledgeBase.search` methods, including the real media decoder and shot segmentation. It measures clip retrieval. The selected clips have **no audio tracks** and the annotations provide no event boundaries, so the results say nothing about soundtrack retrieval or temporal localization.

## Dataset and terms

The source is Meta's [PE Video Dataset](https://huggingface.co/datasets/facebook/PE-Video), released under [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/). Use the dataset for noncommercial evaluation in accordance with those terms. The project code license does not cover the videos or annotations. The repository includes no PE-Video media or query text. The adapter selects an unmodified prefix of a single archive. It never uploads the media to a model service.

For attribution, see Bolya et al., [Perception Encoder](https://arxiv.org/abs/2504.13181) (2025), and Cho et al., *PerceptionLM: Open-Access Data and Models for Detailed Visual Understanding* (2025), cited on the [dataset card](https://huggingface.co/datasets/facebook/PE-Video#citation).

| Field | Fixed value |
|---|---|
| Split | First 32 complete JSON/MP4 pairs of [test/000000.tar](https://huggingface.co/datasets/facebook/PE-Video/tree/43a297dde47e2036721f259397df04b3c338d002/test) |
| Revision | `43a297dde47e2036721f259397df04b3c338d002` |
| HTTP range, inclusive | `bytes=0-56796159` |
| Prefix SHA-256 | `94248e3594687ea6d5a98febaaf1fdf86d82bd28452cf485fdae5679e1710a3a` |
| Video statistics | 32 distinct MP4s, 18,251 frames, approximately 584 seconds in total |
| Queries | 32 distinct `human_caption` strings. The dataset card describes human review and correction of model drafts. |
| Ordering | Shuffle ingestion, then queries, using one Python random generator seeded with 42 |

The prefix ends immediately after the 32nd clip's tar padding. There is no tar trailer. The adapter checks length and SHA-256 before parsing, verifies pair identity and requires every caption. No result-driven filtering, filename matching or caption substitution is permitted. Fixed archive order makes this a reproducible convenience sample with possible ordering bias.

## Run locally

Use the developer checkout with OmniMind installed. The first command downloads about 54.2 MiB via verified byte ranges. Allow an additional 150 MiB of temporary disk space for the extracted clips, index and previews. The `--fetch` option refuses to overwrite a file. Without that flag the command reads the local prefix offline.

```sh
python -m benchmarks.video --fetch --data work/pe-video-test32.tar --output work/pe-video-local.json
python -m benchmarks.video --data work/pe-video-test32.tar --output work/pe-video-repeat.json
```

The default encoder is `local`. For a learned model, follow the [local encoder instructions](embeddings.md), then repeat the second command with `OMNIMIND_ENCODER=gemma` or `gemma+signal` and a separate report path. Each run creates a fresh disposable database. Use a clean shell with OCR, ASR, visual captioning and neural reranking disabled. No remote encoders are enabled by this protocol.

## Scoring

1. Name each clip using the SHA-256 of its bytes. Its content digest is the only title the index receives. Keep annotations outside the index.
2. After ingestion finishes, pass each reviewed caption to `kb.search` in dense mode. Take up to 100 evidence hits. Retain the first occurrence of each document so several windows from one video occupy one rank.
3. Score one positive video per caption. Empty results count as misses. Report Recall@1, @5 and @10, reciprocal rank and normalized discounted cumulative gain truncated at 10. Also report the number of empty rankings, end-to-end indexing time and query latency. No result rows or captions are exported.
4. Compare with the **expected** recall of a uniformly random ordering of all 32 videos, equal to 1/32, 5/32 and 10/32. One successful query changes a recall score by 3.125 percentage points.

This sample is too small to establish state of the art or to compare directly with the complete PVD test split. An apparent miss may also describe an unjudged alternative clip. Use separate data for tuning.

## Measurements on the fixed prefix

| Encoder | Recall@1 | Recall@5 | Recall@10 | nDCG@10 |
| --- | ---: | ---: | ---: | ---: |
| [Local CPU features](../benchmarks/results/pe-video-local.json) | 2/32 | 9/32 | 13/32 | .2028 |
| [EmbeddingGemma 2](../benchmarks/results/pe-video-gemma.json) | 31/32 | 32/32 | 32/32 | .9885 |

Both runs indexed the same 172 windows, without caption generation, OCR, ASR or reranking. The neural run used CUDA BF16. The early local run used a coarse clock, so its latency fields should not be used to compare systems. The experiment measures clip retrieval and has no event-level temporal annotations. Possible pretraining overlap is unknown.

## 中文说明

该评测固定使用 PE-Video 测试分片的前 32 对真实视频和人工复核英文描述，测试文字能否找回目标视频。视频无声，标注不含事件起止时间。每次评估新建临时库，只索引视频和不含语义的内容哈希，查询描述在入库完成后提交。报告只含统计数据。原始数据受 CC BY-NC 4.0 约束，仅在许可范围内用于非商业评测。该小样本不能代表完整公开榜单。
