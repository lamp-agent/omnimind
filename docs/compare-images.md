# Comparing selected visual evidence

This [local check](../benchmarks/compare_images.py) tests whether a reviewer
can compare two specific inputs and cite both sources. No original user
documents, uploads or credential files are needed. It uses a temporary
library and a deliberately configured loopback reviewer.

## Scoring

The runner generates six pairs of cards. Each card has four objects, some
round and some square. It asks which card has more circles, first in the
given order and then in reverse. Each question runs in English and Chinese.
Each language has four first, four second and four equal outcomes. The
24 comparisons share twelve images. A separate four questions ask about
drawing time, which is unavailable from the pictures.

A positive requires one exact label after removing citation numbers, trailing
sentence punctuation and surrounding whitespace. English labels ignore case.
Both original IDs must be cited and have a recorded observation. We also
count pairs answered correctly **in both orders**. The negative probes require
an actual abstention. A response with an unexpected label counts as an error,
even when a reader can infer the intended label from prose.

These are generated regression probes with explicitly supplied input IDs.
They do not measure retrieval, interpretation of real photographs or
open-ended multimodal reasoning.

## Local run

Start a trusted image reviewer on 127.0.0.1 using the [review guidance](perception.md).
Configure the model service with a matching temporary credential. The runner
requires an explicit opt-in and numeric IPv4 loopback. Use a dedicated
process. No existing catalog is opened.

~~~sh
export OMNIMIND_PERCEPTION_URL=http://127.0.0.1:8181/v1/chat/completions
export OMNIMIND_PERCEPTION_MODEL=Qwen3.5-2B-Q4_K_M
export OMNIMIND_PERCEPTION_JSON_SCHEMA=1
python -m benchmarks.compare_images --local-review
python -m benchmarks.compare_images --local-review --choices
python -m benchmarks.compare_images --local-review --transfer
python -m benchmarks.compare_images --local-review --transfer --choices
~~~

We used the [local Qwen3.5-2B model and llama.cpp setup](quote-reader.md#local-reproduction)
on an RTX 4090, adding `--mmproj mmproj-F16.gguf` with the [matching projection](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/blob/f6d5376be1edb4d416d56da11e5397a961aca8ae/mmproj-F16.gguf),
SHA-256 `7035e9cb8d7c6a9681d07eef9a364783e86ea4cd73faab2eabb4f43a101830c7`.
Both approaches use constrained JSON. In the baseline, the question specifies
the labels and the schema permits prose. With `--choices`, the same question
also supplies the labels in the request. The model reports whether the
attribute is observable, supplies facts per source and picks a label from the
allowed set or leaves it empty. The same label options apply on unobservable
questions. The server checks that the response cites both selected images.

## Results

The [four runs](../benchmarks/results/compare-images.json) reuse the exact
same images and order within each task. “Both orders” counts each pair once
per language. Exact scores include citation coverage. “Other text” counts
accepted answers with citations but without the requested exact label.

| Task | Response | Both cited / 24 | Exact / 24 | Both orders / 12 | Other text | Correct refusals / 4 | Median ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Count | Prose | 20 | 1 | 0 | 17 | 3 | 425 |
| Count | Choices | 24 | 17 | 5 | 0 | 2 | 768 |
| Size | Prose | 19 | 0 | 0 | 19 | 2 | 389 |
| Size | Choices | 24 | 12 | 3 | 0 | 2 | 688 |

Development used the counting pictures. Directly restricting claim text to
the supplied labels yielded 8 exact results and 2 correct refusals. Recording
source attributes first raised that to 17 but lost all four refusals.
We then required an explicit availability decision. The final counting run
above repeats the procedure through the product. The reviewer was fixed
before its first run on the size probes. The size probes use six fresh pairs
of orange circles with distractor squares and four questions about undisclosed
production costs.

The strict metric heavily penalizes the baseline for returning full sentences.
It cannot isolate a gain in visual perception. In the size check, the
label-constrained reader was correct in both orders for zero of six English
pairs and three of six Chinese pairs. It still answered two unobservable
questions. Inspect originals before relying on a comparison.

## Same pictures with a 9B reviewer

We reran the [112 original calls](../benchmarks/results/compare-images-9b.json) using the [Qwen3.5-9B Q4_K_M runtime](fact-reader.md#local-setup) with the [matching F16 visual projection](https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/blob/3885219b6810b007914f3a7950a8d1b469d598a5/mmproj-F16.gguf). The projection SHA-256 is `f70dc3509053962b0d0d3ee8a7eacebf5d60aa560cad78254ae8698516ae029f`. For this run add `--mmproj mmproj-F16.gguf` to the 9B model command. Set `OMNIMIND_PERCEPTION_MODEL=Qwen3.5-9B-Q4_K_M`, the perception URL and matching perception key. Repeat the four commands above with the same strict schema setting. Each task uses six image pairs twice per language. Repetitions share both the evidence and the question templates.

| Task | Response | Both cited / 24 | Exact / 24 | Both orders / 12 | Other text | Correct refusals / 4 | Median ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Count | Prose | 24 | 13 | 5 | 0 | 4 | 480 |
| Count | Choices | 22 | 20 | 8 | 0 | 4 | 738 |
| Size | Prose | 22 | 18 | 7 | 0 | 4 | 486 |
| Size | Choices | 24 | 19 | 8 | 0 | 4 | 751 |

With choices, exact count judgments rose from 17 to 20 and exact size judgments from 12 to 19. Count citation coverage fell from 24 to 22. The reviewer refused all four missing-fact probes in each configuration. Even with choices, only eight of twelve pair-language cases per task survived a reversal of the images. Model weights, projector and context capacity differ from the earlier run. These reused synthetic cases cannot measure transfer to new photographs or establish a ranking.

## 中文说明

换用 9B 模型和对应的图像投影后，相同的限定选项题中，计数答对 20/24，大小答对 19/24。两类题分别有 8/12 组在交换顺序后仍然两次答对。以下为早期 2B 模型的结果。

在配置好的多原件复核接口中，传入 `choices` 可限制答案类别。命令行可重复传入
`--choice`。这项合成测试把每对图片交换次序再问一次。新尺寸题的 24 次比较中，
模型每次都引用了两份原件，只有 12 次给出了正确选项。四道无法从图片确定制作费用的
问题中有两道被误答。开放回答若没有遵守选项格式也会被判错。此处的提升包含格式遵循
能力，不能直接解读为视觉理解能力的提升。
