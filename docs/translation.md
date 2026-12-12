# Local Chinese query translation for sound search

English-oriented sound encoders may miss a relevant recording when the search is written in Chinese. With `OMNIMIND_TRANSLATION_PATH` configured, the optional sound search path can send a Chinese query through a local Marian translation model before encoding it. The translator only receives text. It has no domain dictionary, class labels, query log or access to the knowledge base. Switching translation on or off leaves stored vectors unchanged.

## Model and provenance

Five files occupy 449,083,961 bytes (about 428 MiB). Weights are distributed separately from OmniMind.

| Component | Pinned upstream | Files |
| --- | --- | --- |
| Original tokenizer and vocabulary | [Helsinki-NLP/opus-mt-zh-en](https://huggingface.co/Helsinki-NLP/opus-mt-zh-en/tree/cf109095479db38d6df799875e34039d4938aaa6) | `source.spm`, `target.spm`, `vocab.json` |
| Community FP32 ONNX conversion of the Helsinki model | [onnx-community/opus-mt-zh-en](https://huggingface.co/onnx-community/opus-mt-zh-en/tree/8e3032ebeebbacda779fe95efa64c03b962f83f3) | `onnx/encoder_model.onnx`, `onnx/decoder_model_merged.onnx` |

Both model cards specify [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Keep the attribution, license and information about conversion with redistributed models. The translator verifies [five pinned SHA-256 digests](../src/omnimind/translation.py) before opening the tokenizer or creating ONNX sessions. It accepts only those files, runs no repository code and makes no network requests. Keep the directory read-only for the serving process.

## Setup

Install the optional dependencies from the project root.

```sh
python -m pip install -e ".[translation]"
```

Run this Python snippet **once on a connected staging machine**. Copy the resulting `work/translate/model` directory to the serving machine for offline use. The directory may also be populated by a separate artifact manager.

```python
from pathlib import Path
from shutil import copyfileobj
from urllib.request import urlopen

root = Path("work/translate/model")
sources = [
    ("Helsinki-NLP", "cf109095479db38d6df799875e34039d4938aaa6",
     ["source.spm", "target.spm", "vocab.json"]),
    ("onnx-community", "8e3032ebeebbacda779fe95efa64c03b962f83f3",
     ["onnx/encoder_model.onnx", "onnx/decoder_model_merged.onnx"]),
]
for owner, revision, names in sources:
    for name in names:
        dest = root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://huggingface.co/{owner}/opus-mt-zh-en/resolve/{revision}/{name}"
        partial = dest.with_suffix(".part")
        with urlopen(url, timeout=120) as response, partial.open("wb") as out:
            copyfileobj(response, out)
        partial.replace(dest)
```

Set `OMNIMIND_TRANSLATION_PATH` before starting OmniMind. The sound encoder is configured separately using `OMNIMIND_AUDIO_MODE=clap` or `hybrid`. Leave the translation path unset to disable automatic translation. Verify the translator independently in PowerShell with the following commands.

```powershell
$env:OMNIMIND_TRANSLATION_PATH = (Resolve-Path work/translate/model).Path
python -c "from omnimind.translation import LocalTranslator; print(LocalTranslator().english('明天下午三点见'))"
```

To run the real model test with the development dependencies installed, set `OMNIMIND_TEST_TRANSLATION=1` and run `python -m pytest tests/test_translation.py`. By default the tests use simulated sessions and require no weights or network access.

## Operational limits

Reuse a `LocalTranslator()` instance across queries. Each instance serializes calls and uses CPU-only ONNX Runtime with two intra-op threads, sequential execution and no idle spinning. The tokenizer uses one thread. A three-beam search replays the full prefix, with a maximum of 96 decoding steps. Input over 512 trimmed characters or 128 source pieces raises `ValueError`. A missing or mismatched file also raises `ValueError`. Inference failures raise `RuntimeError` and never trigger remote translation.

The caller decides whether a query needs translation. Translation can lose names, negation or acoustic detail, especially in short or mixed-language queries. Evaluate it on representative traffic before enabling it broadly. Retain the original language for other retrieval paths.
