# Windows local launcher · Windows 本地启动

Use [scripts/start-local.ps1](../scripts/start-local.ps1) from a checkout in
Windows PowerShell 5.1 or PowerShell 7. The launcher runs one foreground server
at [http://127.0.0.1:8765/](http://127.0.0.1:8765/). Press **Ctrl+C** in that
terminal to stop it. The catalog and the original files remain on disk.

## One-click profiles · 双击启动

After installing a profile, double-click [Start-OmniMind.cmd](../Start-OmniMind.cmd) in the repository root. Run `.\Start-OmniMind.cmd --check` in PowerShell to check prerequisites without starting the server. The shortcut does not install packages, download models or contact an inference service. Run the PowerShell script directly to choose explicit locations or an alternative port.

- If both `.venv-neural\Scripts\python.exe` and `models\embeddinggemma-2\model.safetensors` exist, the shortcut selects the separate neural library, enables OCR and runs Gemma with signal matching on CPU. It also enables transcription if `models\whisper-tiny\model.bin` exists. Supply complete local snapshots. A partial snapshot can fail validation.
- Otherwise it selects the lightweight library using `.venv`. These two libraries are independent. A failure when starting the neural profile is reported to the user.

仓库根目录的 `Start-OmniMind.cmd` 会打开本地浏览器。神经模式需要 `.venv-neural` 环境，安装 `.[gemma,ocr,asr]` 并准备完整的本地模型目录。启动后首次推理会加载权重。查看终端输出可确认当前模式与资料目录。按 Ctrl+C 停止服务，资料会保留。脚本不自动下载模型。

## Verify one local process end to end

Install the `dev`, `gemma`, `ocr` and `asr` extras in the same environment. Set `OMNIMIND_GEMMA_TEST_PATH` to a local snapshot and the `OMNIMIND_TEST_OCR_*` and `OMNIMIND_TEST_ASR_*` test variables from [the enrichment guide](enrich.md). Use a short recording and a clear image with a known phrase. Then run the optional CPU test.

```powershell
.\.venv-neural\Scripts\python.exe -m pytest -q tests/test_neural_integration.py -rs
```

It creates an isolated temporary catalog and drives the HTTP application directly. It imports and searches a Chinese note, the two supplied samples, a generated video with audio and a PDF. It verifies evidence IDs, recognized words, the video time range and one cited answer. Modality filters deliberately limit the candidate set. Use [the evaluation suites](evaluation.md) to measure ranking quality.

## 快速开始

在仓库根目录打开 PowerShell。如果已经有安装依赖的 Python 3.11+ 虚拟环境，
直接用 `-Environment` 指定该环境的目录。首次安装可使用以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\scripts\start-local.ps1 -OpenBrowser
```

默认使用 CPU 上的轻量检索，支持文本、图片、音频、视频和文档，无需下载模型。
如果要用中文描述检索图片、声音或视频中的语义，请使用本地 Gemma 模式。
先按 [EmbeddingGemma 2 指南](gemma.md) 准备依赖和权重，再将下列示例中的路径替换为
本机对应路径。可将权重放在仓库外部，或放在 Git 忽略的本机 models 目录下。

```powershell
.\scripts\start-local.ps1 -Environment 'D:\envs\knowledge' -GemmaPath 'D:\models\embeddinggemma-2' -CheckOnly
.\scripts\start-local.ps1 -Environment 'D:\envs\knowledge' -GemmaPath 'D:\models\embeddinggemma-2' -OpenBrowser
```

传入 `-GemmaPath` 自动切换至 `gemma+signal`。默认使用 CPU，如已安装匹配的 CUDA 版
PyTorch，可追加 `-Device cuda` 或指定 `-Device cuda:0`。预检会导入所需库、读取本地模型
文件并计算标识，检查现有索引是否匹配。它不会生成新索引或执行模型推理。
实际运行时第一次需要编码的请求才会加载模型，建议先用少量资料验证。

默认模式和 Gemma 模式分别保存在仓库下的 `.omnimind-local` 与
`.omnimind-gemma-signal`。切换模型或启用 OCR、语音识别后，需要重新导入资料才能得到相应结果。
如果还要使用另一套权重，建议指定新的 `-DataDirectory`，避免混用不同的向量空间。
已有 CLI 索引也可通过此参数打开，编码器及权重须一致。

## English quickstart

Install the project once from the checkout using the first two commands above.
The launcher reads this checkout's source and uses the selected environment
for dependencies. It does not activate a virtual environment in your shell,
install software or fetch checkpoints. With the default lightweight profile,
run `.\scripts\start-local.ps1 -OpenBrowser`. For learned retrieval, prepare
[EmbeddingGemma 2](gemma.md) and pass `-GemmaPath` as shown above.

To start from a different working directory, give the script's absolute path.
Paths with spaces are supported. For example:

```powershell
& 'D:\projects\omnimind\scripts\start-local.ps1' -Environment 'D:\envs\knowledge' -DataDirectory 'D:\libraries\team local' -Port 8790
```

## Options

| Parameter | Purpose |
| --- | --- |
| `-Environment` | Existing environment directory with `Scripts\python.exe` or `python.exe`. Defaults to the checkout's `.venv`. |
| `-Encoder` | `local` by default. Providing `-GemmaPath` selects `gemma+signal` automatically. Conflicting arguments are rejected. |
| `-GemmaPath` | Local EmbeddingGemma 2 snapshot containing `model.safetensors`, processor, tokenizer and configuration files. |
| `-Device` | Gemma device. Defaults to `cpu`. Use `cuda` or `cuda:N` with compatible hardware and PyTorch. |
| `-WhisperPath` | Local faster-whisper model directory with `model.bin`, `tokenizer.json` and `config.json`. CPU int8 transcription. |
| `-Ocr` | Read visible text in images, PDF pages and representative video frames. |
| `-OcrFrames` | Enable OCR and also inspect additional sampled video frames. This costs more time. |
| `-DataDirectory` | Explicit catalog and object-store location. Defaults to separate `.omnimind-local` and `.omnimind-gemma-signal` directories under the checkout. |
| `-Port` | Local TCP port, default 8765. The listener is fixed to 127.0.0.1. |
| `-CheckOnly` | Check dependencies, model fingerprints, selected CUDA device and existing index compatibility. No web server, inference or index creation. |
| `-OpenBrowser` | Open the workspace in your default browser after the web app responds. Otherwise follow the URL in the terminal. |

## Optional OCR and speech

Install extras in the same environment that runs the launcher. Supply a local
CTranslate2 Whisper snapshot. These steps assume the example virtual environment
already contains Gemma's dependencies.

```powershell
& 'D:\envs\knowledge\Scripts\python.exe' -m pip install -e '.[ocr,asr]'
.\scripts\start-local.ps1 -Environment 'D:\envs\knowledge' -GemmaPath 'D:\models\embeddinggemma-2' -WhisperPath 'D:\models\faster-whisper-small' -Ocr -OpenBrowser
```

For an offline CPU workspace without Gemma, omit `-GemmaPath` and keep either
or both enrichment options. Enrichment runs during ingestion. Re-import the
originals to populate new text and timestamps in older records.

## Connecting other clients

The launcher sets model and home options for its own Python process. It does
not change the caller's environment. For the CLI or [MCP server](mcp.md),
use the absolute data path printed at startup as `OMNIMIND_HOME`. Set
`OMNIMIND_ENCODER` to `local` or `gemma+signal`. For the latter, also provide
the same `OMNIMIND_GEMMA_PATH` and `OMNIMIND_GEMMA_DEVICE`. Each process
performing model inference can require a separate copy of the weights.

The launcher preserves `OMNIMIND_ACCESS_FILE`, `OMNIMIND_TENANT` and
`OMNIMIND_MAX_UPLOAD_MB` if configured. Other inherited `OMNIMIND_*` settings,
including external API endpoints and LampOS integrations, are cleared in the
child. For a custom deployment, use `omnimind serve` with explicit settings
instead. The default loopback workspace grants local access to the selected
library. Use a grant file on shared machines. Keep private originals, model
weights, access grants and generated indexes out of source control.

If the port is busy, try `-Port 8790`. When the launcher reports an encoder
mismatch, keep the existing catalog intact and choose an empty directory for
the new model. Check a running local instance with
`Invoke-RestMethod http://127.0.0.1:8765/api/status` in a second terminal.
With access control enabled, make an authorized request.
