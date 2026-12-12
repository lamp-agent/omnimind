# OmniMind

**Search a page, a sound or a moment. Give your agent the evidence.**

[简体中文](README.zh-CN.md) · [LampOS](integrations/lampos/README.md) · [MCP](docs/mcp.md) · [API](docs/server.md) · [Experiments](benchmarks/)

OmniMind is a self-hosted knowledge base for documents, images, audio and video. It keeps the original file and maps search results to immutable evidence IDs, ordered passages, PDF pages and time ranges. You can open a result, follow shared references, or use the evidence itself as a new query.

It runs on a laptop with no hosted services. The default CPU encoder compares lexical and measurable media features. For open-vocabulary cross-modal retrieval, use [EmbeddingGemma 2](docs/gemma.md) or a [WeMM-Embedding-Omni server](docs/embeddings.md). No weights are bundled.

## Try it locally

Use Python 3.11 or later and a recent SQLite build with FTS5. From a clean checkout:

~~~sh
git clone https://github.com/lamp-agent/omnimind.git
cd omnimind
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS or Linux: source .venv/bin/activate
python -m pip install -e ".[dev]"
omnimind ingest examples/library -c exhibit
omnimind search "潮汐" -c exhibit
omnimind ask "Where is the Tide sound exhibit?"
omnimind serve
~~~

Open [the workspace](http://127.0.0.1:8765/) and try a photo or a short recording. Documents with the same source name in one collection publish new revisions. The [API reference](http://127.0.0.1:8765/api/docs) works offline. Stop the server with Ctrl+C.

The default library is `.omnimind` under the current working directory. Set `OMNIMIND_HOME` to an absolute path to share an index across the CLI, HTTP server and MCP clients. Choose one encoder per index. Use a fresh directory when changing encoders.

## What happens to a file?

1. [Extract](docs/media.md) bounded passages, pages, shots and synchronized waveforms. Optional [OCR, transcription and captions](docs/enrich.md) add a searchable text path.
2. Encode each segment and commit a version, evidence coordinates, links and the sparse and dense indexes together. Duplicate ingestion of an unchanged source is idempotent.
3. Search by text, file or evidence ID. The hybrid ranker combines FTS5, embedding similarity and query coverage. A hit can link to neighboring passages and other sources mentioning the same explicit identifier.
4. [Answer](docs/answers.md) with local extracts or optional model synthesis. Evidence locators come from the catalog. The workspace can seek to a timestamp and show previous revisions.
5. Share selected collections through the [read-only MCP tools](docs/mcp.md) or [LampOS runtime extension](integrations/lampos/README.md). Both use the same engine.

## Modes and boundaries

| Need | How |
| --- | --- |
| Offline smoke test | The default `local` backend needs no downloads after installation. It has no general language or vision understanding. |
| Neural search on one machine | Install `.[gemma]`, provide a local snapshot and choose `OMNIMIND_ENCODER=gemma`. |
| Separately hosted inference | Set `OMNIMIND_ENCODER=wemm` and configure the [Transformers HTTP adapter](docs/embeddings.md). |
| Evidence-backed answers | Local extraction uses available text. Enable OCR, ASR or captions when the relevant information lives only in pixels or sound. |
| Multiple users | Configure `OMNIMIND_ACCESS_FILE` and named grants **before** making a network bind. Start with [the deployment notes](docs/server.md). |

This is a single-node research system. Raw originals and derived data live on disk. Treat local filesystem access as administrative. Model endpoints you enable can receive private user data. Keep the default loopback listener private. The default search path scans authorized vectors in bounded blocks. Large installations should measure ingestion throughput, memory and query quality on their own data.

## Reproduce the evaluation

~~~sh
python -m pytest -q
python -m benchmarks --suite synthetic --output work/development.json
python -m benchmarks --suite transfer --output work/transfer.json
~~~

The generated suites are regression fixtures. They do not establish state-of-the-art performance. Public corpus adapters include BEIR and ESC-50. Bring the datasets separately and follow their terms. Scores for a model on its own cannot establish the quality of this pipeline.

[Apache-2.0](LICENSE) covers this repository's code. Models, test datasets and third-party libraries retain their own licenses.
