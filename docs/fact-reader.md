# Checked short answers

Use the optional `fact` reader for a single name, date, identifier or short quotation. For example, ask “Which order number appears on the March replacement notice?” The response contains one copied answer and one citation, or a refusal. The [default reader](answers.md) can return longer extracts and runs without a model service. The [quote reader](quote-reader.md) requires an additional extractive model. The fact reader uses one chat endpoint for both passes.

## What the service checks

1. Search 16 authorized chunks. Add up to three introductory chunks from the top document at the same revision. Keep up to six distinct chunks by default, including the top hit. With `OMNIMIND_ANSWER_HOPS=2`, linked evidence may fill remaining slots. Lookups use the caller's grants and collection scope.
2. Split the selected text into numbered excerpts. The first request carries the question and excerpts, with at most 1,200 characters per chunk, 6,600 UTF-8 bytes of source text overall, 64 excerpts and eight chunks. These limits exclude the prompt, question and JSON overhead. For long chunks the reader tries to center the window on a matching passage.
3. Ask the model to indicate missing evidence or propose an excerpt index and an answer of at most 240 characters. The server requires one exact occurrence within the nominated excerpt. It rejects an invalid index, duplicate occurrences, embedded citation markers, partial ASCII words and some partial numbers. It never relocates the answer using a different excerpt.
4. Check the question and proposed answer with the same model in a new request. Supply the original text with up to 480 characters on either side. A strict boolean confirmation is required. Missing evidence, an invalid selection or a negative verdict leads to refusal. Transport or provider faults surface as errors.
5. Build the citation from the authorized source. The returned `supports[0].start` and `end` count Unicode code points from the start of the **cited chunk** using a half-open interval. Use the evidence ID to inspect the original, including the document version, page or media timestamp when present.

A positive verdict checks the model's interpretation. Both passes can repeat the same mistake. The second pass can see another nearby occurrence of the same text. Check the highlighted position and its surrounding source before using a consequential answer. With images, audio and video this reader sees indexed text such as captions, OCR or transcripts. Use [original-media review](perception.md) for visual or acoustic evidence.

## Local setup

Choose a trusted OpenAI-compatible chat endpoint with strict JSON Schema support. Configure an API key on the service and the corresponding `OMNIMIND_ANSWER_API_KEY` in the client environment. Do not commit keys or store them in scripts. The operator chooses the endpoint. A hosted HTTPS endpoint receives the question, source excerpts and possibly a second request with surrounding text. For a local deployment, check that the service binds only to loopback and that its logging and forwarding policies fit your data.

We used the [Qwen3.5 9B Q4_K_M file](https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/blob/3885219b6810b007914f3a7950a8d1b469d598a5/Qwen3.5-9B-Q4_K_M.gguf), SHA-256 `03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8`, with the [same llama.cpp b13171 runtime](quote-reader.md#local-reproduction) on an RTX 4090. The wheel includes no model weights. Set a temporary `LLAMA_API_KEY` on the model process. These commands use a POSIX shell, an available local port and a separate client shell.

~~~sh
llama-server -m Qwen3.5-9B-Q4_K_M.gguf --alias Qwen3.5-9B-Q4_K_M \
  --host 127.0.0.1 --port 8181 --offline --no-ui --load-mode none --no-slots \
  --threads-http 2 -t 2 -tb 2 -np 1 -c 8192 -b 512 -ub 256 --cache-ram 0 \
  --no-cache-prompt --no-context-shift --device CUDA0 -ngl all --fit off \
  --reasoning off --temp 0 --seed 42
~~~

~~~sh
export OMNIMIND_ANSWER_READER=fact
export OMNIMIND_ANSWER_URL=http://127.0.0.1:8181/v1/chat/completions
export OMNIMIND_ANSWER_MODEL=Qwen3.5-9B-Q4_K_M
export OMNIMIND_ENCODER=local OMNIMIND_CACHE_MB=160 OMNIMIND_ANSWER_HOPS=1
omnimind status
omnimind ask "Which order number appears on the March replacement notice?"
~~~

Ask about a document that you have ingested. The same settings apply when starting `omnimind serve`. The [Windows launcher](local.md) requires an explicit `-FactReader` flag and accepts only a local endpoint. The workbench displays the active mode. For offline defaults, unset the reader, URL, model and key in the client shell before restarting.

## Development evidence

We used the same 50 panel A development questions throughout. Each row awards one point per exactly anchored positive or correct refusal. Exploratory variants used cached search hits. The last row reran the product API including retrieval.

| Method | Exact answer and location / 25 | Correct refusal / 25 | Total / 50 |
| --- | ---: | ---: | ---: |
| [Earlier TinyRoBERTa + 2B agreement](../benchmarks/results/grounded-qa/quote-dev-a.json) | 5 | 24 | 29 |
| Two introductions, single pass with 2B | 7 | 17 | 24 |
| Same single pass with 9B | 8 | 7 | 15 |
| One introduction, narrower context, explicit status and second pass with 9B | 10 | 21 | 31 |
| [Final fact reader with 9B](../benchmarks/results/grounded-qa/fact-dev-a.json) | 10 | 23 | 33 |

The last variant also added missing-fact examples, a smaller input budget and phrase checks. These exploratory changes are confounded. The development result alone cannot isolate the benefit of a model, a prompt or the extra call. The final variant supplied 20 answers. Thirteen matched the accepted text and ten matched the required location too. See [the independent panel comparison](grounded-qa.md) and the [small bilingual business diagnostic](business-qa.md) for separate tests.

## Reproduce the paired test

Prepare [panel C](grounded-qa.md#panel-c) with the A, B and C source shards, then stop any writers to the benchmark catalog. Keep the endpoint above running locally. Install PyArrow, the span dependencies (ONNX Runtime and tokenizers) and the [pinned span weights](span-model.md) for the two comparison readers.

~~~sh
python -m pip install -e ".[span]" pyarrow
export OMNIMIND_SPAN_PATH="$PWD/models/tinyroberta-squad2"
python -m benchmarks.grounded_comparison --local-quote --output work/grounded-comparison.json
~~~

The [portable comparison](../benchmarks/grounded_comparison.py) runs four readers on independent temporary copies of the same prepared index. Only fact and quote get the configured endpoint. The benchmark accepts only a numeric IPv4 loopback chat URL and requires explicit opt-in. It fixes panel C, the 350 test questions, local exact retrieval, one hop, limit six and a 160 MiB cache. It validates the ordered question digest for each run, keeps paired outcomes in memory and writes aggregate results only.

The [frozen run settings](../benchmarks/results/grounded-qa/panel-c-settings.json) record the original source hashes and dependency versions. In our measurement a local wrapper verified the source and model files, selected the questions once in memory, launched a fresh authenticated server for each model reader and inspected the same score function's outputs. The portable script reselects the identical questions on each pass and leaves service startup to the operator. Local SQLite file checksums, timings and some model choices can vary across installations. Check corpus and question digests before comparing scores.
