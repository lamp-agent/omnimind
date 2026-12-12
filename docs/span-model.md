# Extractive answers with a local CPU reader

A reader scores a question against the text of each authorized passage. Every returned answer is an exact substring of one passage, with offsets into the original Python string. The reader also scores the alternative that the passage has no answer. Both models were trained on [SQuAD 2.0](https://rajpurkar.github.io/SQuAD-explorer/), which includes unanswerable questions.

## Choose a snapshot

| Local directory | Recommended use | Download size | Sources and model license |
| --- | --- | ---: | --- |
| `models/tinyroberta-squad2` | English, low CPU latency | 81.7 MiB | [deepset TinyRoBERTa](https://huggingface.co/deepset/tinyroberta-squad2) and its [pinned ONNX conversion](https://huggingface.co/onnx-community/tinyroberta-squad2-ONNX/tree/7c9f69b7e6228375169a4553bcfa6639152e3a69) both specify [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). |
| `models/xlmr-squad2` | Multilingual text including Chinese and English | 282.0 MiB | [deepset distilled XLM-R](https://huggingface.co/deepset/xlm-roberta-base-squad2-distilled) specifies MIT. Its [ONNX model card](https://huggingface.co/onnx-community/xlm-roberta-base-squad2-distilled-ONNX) identifies the automated conversion and lists no separate license. |

The repository contains no model weights. Review the relevant terms before redistributing artifacts and keep attribution with them. The reader loads only the specific pairs of `tokenizer.json` and `onnx/model_int8.onnx` in the [SHA-256 allowlist](../src/omnimind/span_model.py). It executes no model repository code, calls no hosted inference service and needs no network at runtime.

## Install and verify

Install the optional dependencies with `python -m pip install -e ".[span]"` from the project root. Run the following Python script once on a connected staging machine. Set `name` to the desired model. Copy the verified directory to the offline server and make it read-only for the serving process.

```python
from pathlib import Path
from shutil import copyfileobj
from urllib.request import urlopen

from omnimind.span_model import verify_span_model

name = "tinyroberta-squad2"
snapshots = {
    "tinyroberta-squad2": (
        "tinyroberta-squad2-ONNX",
        "7c9f69b7e6228375169a4553bcfa6639152e3a69",
    ),
    "xlmr-squad2": (
        "xlm-roberta-base-squad2-distilled-ONNX",
        "484112fae76dde6ad01b640192d559cbc2d488e1",
    ),
}
repo, revision = snapshots[name]
directory = Path("models") / name
for filename in ("tokenizer.json", "onnx/model_int8.onnx"):
    dest = directory / filename
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://huggingface.co/onnx-community/{repo}/resolve/{revision}/{filename}"
    partial = dest.with_suffix(".part")
    with urlopen(url, timeout=120) as response, partial.open("wb") as out:
        copyfileobj(response, out)
    partial.replace(dest)

print(verify_span_model(directory))
```

Set `OMNIMIND_SPAN_PATH` before starting the application. For example, verify the selected snapshot on Windows without creating a model session.

```powershell
$env:OMNIMIND_SPAN_PATH = (Resolve-Path models/tinyroberta-squad2).Path
python -c "from omnimind.span_model import verify_span_model; print(verify_span_model())"
```

To run the real model test, set `OMNIMIND_TEST_SPAN=1` and run `python -m pytest tests/test_span_model.py` with the development dependencies installed. The default unit tests run without ONNX Runtime, model weights or network access.

## Reader contract

```python
from omnimind.span_model import SpanModel

reader = SpanModel()  # Or pass a local directory explicitly.
passages = [
    "After the meeting, Shannon went to the library.",
    "Morgan went to the concert before lunch.",
]
results = reader.predict("Where did Shannon go after the meeting?", passages)
for passage, result in zip(passages, results, strict=True):
    if result is None or result.margin <= 0:
        continue
    assert passage[result.start:result.end] == result.text
    print(result.text, result.start, result.end, result.margin)
```

- Pass only text the caller is authorized to read. Results preserve input order. An empty context or a context with no usable token boundaries yields `None`.
- Offsets count Python Unicode code points from zero. The end is exclusive. Leading and trailing whitespace is excluded. When displaying offsets in a UTF-16 UI, convert the indices against the same original passage first.
- Each window contributes its best valid span of up to 32 tokens. `score` sums the start and end logits. `null_score` sums the two logits at the initial `<s>` marker. `margin = score - null_score` compares both hypotheses in the **same window**. The highest margin across overlapping windows wins. A negative margin remains available for diagnostics.
- The example uses zero as an illustrative decision threshold. A positive margin can still be wrong. Calibrate abstention on independent, representative questions, separately for each model, language, corpus and retrieval depth. Taking a maximum over more windows increases opportunities for a false positive. The reader cannot verify the truth of a passage.

## Limits and CPU measurements

| Input | Limit |
| --- | --- |
| Question | 1,024 characters and 128 tokenizer tokens |
| Context | 8,192 characters per passage |
| Request | 24 passages and 64 total windows |
| Window | 384 tokens including the question and four special tokens, with 96 overlapping context tokens |

Excess input raises `ValueError` before ONNX inference. Missing or mismatched files fail verification. Reuse a reader across calls. Each reader serializes requests, uses CPUExecutionProvider with two intra-op threads and evaluates one unpadded window at a time. This keeps dynamic quantization independent of other passages in the request.

The following local timing check used an Intel Core i9-13900KF, Python 3.12.10, ONNX Runtime 1.24.4 and tokenizers 0.22.2. Each row measures 20 calls to `predict` on one passage after one warm-up. Times include tokenization, model execution and offset selection. The 95th percentile is the 19th ordered sample. These are small latency checks, with no retrieval or accuracy benchmark included.

| Reader | Input | Total tokens | Median | p95 |
| --- | --- | ---: | ---: | ---: |
| TinyRoBERTa | Short English | 22 | 7.21 ms | 8.94 ms |
| TinyRoBERTa | Longer English | 118 | 21.32 ms | 25.18 ms |
| XLM-R | Short English | 25 | 18.79 ms | 23.72 ms |
| XLM-R | Longer English | 121 | 83.23 ms | 95.95 ms |
| XLM-R | Short Chinese | 19 | 19.82 ms | 26.05 ms |

INT8 logits can change with the inference runtime even for the same model
files. On this machine, for “Where did Shannon go after the meeting?” and
the unrelated passage “Morgan went to the concert before lunch.”, XLM-R's
best span was “lunch”. Its margin was −7.72 on ONNX Runtime 1.24.4 and
+0.55 on 1.32.0. Swapping tokenizers 0.22.2 and 0.23.3 did not change
those results on either runtime. The matching library passage scored +8.85
on both. The product's default threshold of 8 accepts the matching passage
and declines the distractor on both versions. Record the inference runtime
along with the model hash and repeat calibration after upgrades.

The short English input is the first passage above. For longer English input, prefix it with `"The report includes background material. " * 16`. The Chinese example asks `小王去了哪里？` about `今天下午，小王去了图书馆借书。`. The model returned `图书馆` at `[9, 12)` with margin +9.16. Changing the question to `小王几岁了？` gave a margin of −14.09. Neither example establishes a language-wide accuracy rate.
