# Checking a short extract with an independent reader

Use this experimental mode for one fact that appears explicitly in plain text, a PDF, OCR output, a transcript or a caption. The regular [answer reader](answers.md) remains the default. Multi-part questions, calculations and facts spread across multiple sources fall outside the short-answer contract.

## What reaches the model

1. Search under the caller's tenant and collection permissions. Read at most eight distinct text windows from the retrieved evidence. A [local ONNX reader](span-model.md) proposes short answers. For each proposal the score is the span's start and end logit sum minus the no-answer sum and the natural logarithm of its one-based context rank.
2. Retain up to three proposals scoring at least −5. The request's `limit` may reduce that number. If none qualify, return an empty answer with no citations and make no model request.
3. Send only the question and numbered excerpts to the configured chat endpoint. Each excerpt includes up to 420 characters on either side of the local proposal. The model receives no proposed answer field, offsets, filenames, IDs or scores. The selected excerpts can still contain private information.
4. Ask the chat model to return one short phrase or an empty answer using a strict JSON schema. Compare that phrase with each local proposal using NFC normalization, case folding and whitespace splitting. Preserve punctuation, signs and decimal separators. If several match, keep the highest-scoring local proposal. Return the **original unmodified source string** and its offsets. A missing agreement produces an abstention. A transport error is an operational failure.

Both readers see the same evidence. They can make the same mistake. A matching answer in a misleading passage can still be wrong. Always inspect the cited passage before relying on an answer.

## Local reproduction

Use an isolated process with access to a local [Qwen3.5-2B](https://huggingface.co/Qwen/Qwen3.5-2B) endpoint. The trial used the [Unsloth Q4_K_M conversion](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/tree/f6d5376be1edb4d416d56da11e5397a961aca8ae), SHA-256 `aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223`. The Windows x64 CUDA 12.4 archive for [llama.cpp b13171](https://github.com/ggml-org/llama.cpp/releases/tag/b13171) had SHA-256 `eeb76673d161f9711eccc069628d922ed2e21447f9204908a8b51c48bf07207b`. We used the system CUDA runtime and an RTX 4090. These artifacts are separate downloads subject to their own terms.

Set a temporary `LLAMA_API_KEY` on the model process and give the client a matching `OMNIMIND_ANSWER_API_KEY` using your local secret manager. Use a free loopback port and the same number in both commands. The reproduction uses 8181 as an example.

~~~sh
llama-server -m Qwen3.5-2B-Q4_K_M.gguf --alias Qwen3.5-2B-Q4_K_M \
  --host 127.0.0.1 --port 8181 --offline --no-ui --no-slots --threads-http 2 \
  -t 2 -tb 2 -np 1 -c 4096 -b 512 -ub 256 --cache-ram 0 --no-cache-prompt \
  --no-context-shift --device CUDA0 -ngl all --fit off --reasoning off --temp 0 --seed 42
~~~

In a separate shell, install the span dependencies, prepare the [pinned TinyRoBERTa snapshot](span-model.md), and use the following environment.

~~~sh
python -m pip install -e ".[span]"
export OMNIMIND_ANSWER_READER=quote
export OMNIMIND_SPAN_PATH="$PWD/models/tinyroberta-squad2"
export OMNIMIND_ANSWER_URL=http://127.0.0.1:8181/v1/chat/completions
export OMNIMIND_ANSWER_MODEL=Qwen3.5-2B-Q4_K_M
export OMNIMIND_ENCODER=local OMNIMIND_CACHE_MB=160 OMNIMIND_ANSWER_HOPS=1
omnimind ask "When does the museum open?"
~~~

The question and excerpts can leave the machine if an external endpoint is configured in the product. The [Natural Questions evaluation](grounded-qa.md) limits this adapter to an explicitly enabled numeric IPv4 loopback endpoint. After preparing the two panels as described there, repeat the two runs with the same model process settings.

~~~sh
python -m benchmarks.grounded_qa --panel A --split dev --local-quote --output work/quote-dev-a.json
python -m benchmarks.grounded_qa --panel B --split test --local-quote --output work/quote-test-b.json
~~~

## Development history

The same 25 answerable and 25 null questions from panel A informed the design. With a direct chat request for a passage number and copied phrase, none of the 25 positive items matched the exact answer and position together. Only 5 of the 25 null questions received abstentions. A second variant that showed the proposals and asked the chat model to choose an index scored 6 and 13 respectively. We discarded both implementations. They were exploratory runs and are described here to make the selection process explicit.

The [agreement run](../benchmarks/results/grounded-qa/quote-dev-a.json) obtained 5/25 precise answers and 24/25 correct abstentions. It returned only nine answers, five of which matched the reference span exactly. The small number of answers makes the accuracy estimate uncertain. The result on a separate set of articles appears in [the panel B comparison](grounded-qa.md). No further decisions on this reader were made using panel B outcomes.

## 中文说明

这个实验模式只适合查找可直接摘录的单个事实。它先在本地提出候选答案，再把问题及候选周围的原文发给配置的模型独立作答。两者不一致时拒答。模型收到的片段可能含敏感内容。使用前务必核对端点与资料使用范围。返回的文字来自原始证据，仍应核对上下文和提问条件。多个来源共同回答的问题优先保留默认模式。
