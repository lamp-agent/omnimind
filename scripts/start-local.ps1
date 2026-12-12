#Requires -Version 5.1
<#
.SYNOPSIS
Start a single offline OmniMind workspace on 127.0.0.1.
.EXAMPLE
.\scripts\start-local.ps1 -OpenBrowser
.EXAMPLE
.\scripts\start-local.ps1 -Environment 'D:\envs\knowledge' -GemmaPath 'D:\models\embeddinggemma-2' -Device cuda -Ocr
#>
[CmdletBinding()]
param(
    [string] $Environment,
    [ValidateSet('local', 'gemma+signal')]
    [string] $Encoder = 'local',
    [string] $GemmaPath,
    [ValidatePattern('^(cpu|cuda(:[0-9]+)?)$')]
    [string] $Device = 'cpu',
    [string] $WhisperPath,
    [switch] $Ocr,
    [switch] $OcrFrames,
    [string] $DataDirectory,
    [ValidateRange(1, 65535)]
    [int] $Port = 8765,
    [switch] $CheckOnly,
    [switch] $OpenBrowser
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = (Get-Item -LiteralPath (Join-Path $PSScriptRoot '..')).FullName
$source = Join-Path $root 'src'
if (-not $Environment) { $Environment = Join-Path $root '.venv' }

function Resolve-OmniMindDirectory([string] $Path, [string] $Label) {
    if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
        throw "$Label directory is missing. See docs/local.md."
    }
    $item = Get-Item -LiteralPath $Path
    if ($item.PSProvider.Name -ne 'FileSystem') { throw "$Label requires a filesystem path." }
    return $item.FullName
}

$venv = Resolve-OmniMindDirectory $Environment 'Python environment'
$python = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    $python = Join-Path $venv 'python.exe'
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Specify an installed Python 3.11+ environment with -Environment. See docs/local.md.'
}
if (-not (Test-Path -LiteralPath (Join-Path $source 'omnimind\server.py') -PathType Leaf)) {
    throw 'Run this launcher from a complete OmniMind checkout.'
}
if ($GemmaPath -and -not $PSBoundParameters.ContainsKey('Encoder')) {
    $Encoder = 'gemma+signal'
}
if ($Encoder -eq 'gemma+signal') {
    if (-not $GemmaPath) { throw 'Pass -GemmaPath with the local EmbeddingGemma 2 snapshot.' }
    $gemma = Resolve-OmniMindDirectory $GemmaPath 'Gemma'
    $profile = '.omnimind-gemma-signal'
} else {
    if ($GemmaPath -or $Device -ne 'cpu') {
        throw 'The local encoder uses CPU. Omit -Encoder local when passing -GemmaPath.'
    }
    $gemma = '-'
    $profile = '.omnimind-local'
}
$whisper = if ($WhisperPath) { Resolve-OmniMindDirectory $WhisperPath 'Whisper' } else { '-' }
$ocrMode = if ($OcrFrames) { 'frames' } elseif ($Ocr) { '1' } else { '0' }
$action = if ($CheckOnly) { 'check' } elseif ($OpenBrowser) { 'open' } else { 'serve' }
if (-not $DataDirectory) { $DataDirectory = Join-Path $root $profile }
$data = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DataDirectory)
if (Test-Path -LiteralPath $data -PathType Leaf) { throw 'DataDirectory must be a directory.' }

# Only the child gets these settings. Pass values as arguments, never as executable text.
$parameters = @('-I', '-B', '-X', 'utf8', '-', $source, $data, $Encoder.ToLowerInvariant(),
    $gemma, $Device.ToLowerInvariant(), $whisper, $ocrMode, $Port, $action)
@'
import os
import socket
import sqlite3
import sys
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit("OmniMind needs Python 3.11 or later.")
source, data, encoder, gemma, device, whisper, ocr, port, action = sys.argv[1:]
sys.path.insert(0, source)
keep = {"OMNIMIND_ACCESS_FILE", "OMNIMIND_TENANT", "OMNIMIND_MAX_UPLOAD_MB"}
for name in list(os.environ):
    if name.startswith("OMNIMIND_") and name not in keep:
        del os.environ[name]
os.environ.update(OMNIMIND_HOME=data, OMNIMIND_ENCODER=encoder, OMNIMIND_OCR=ocr,
                  OMNIMIND_GEMMA_DEVICE=device, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
if gemma != "-":
    os.environ["OMNIMIND_GEMMA_PATH"] = gemma
if whisper != "-":
    os.environ["OMNIMIND_ASR_MODEL"] = whisper

host = "127.0.0.1"
url = f"http://{host}:{port}/"
try:
    import uvicorn
    from omnimind.config import Access
    from omnimind.core import KnowledgeBase
    from omnimind.embeddings import Encoder
    from omnimind.enrich import Enricher
    from omnimind.server import create_app

    Access()
    model, enrichment = Encoder(), Enricher()  # Validate and hash checkpoints once.
    if gemma != "-":
        import torch
        from transformers import EmbeddingGemma2Model, EmbeddingGemma2Processor
        if device.startswith("cuda"):
            index = int(device.partition(":")[2] or "0")
            if not torch.cuda.is_available() or index >= torch.cuda.device_count():
                sys.exit("CUDA device unavailable. Try -Device cpu or check your PyTorch build.")
    if whisper != "-":
        from faster_whisper import WhisperModel
    if ocr != "0":
        from rapidocr_onnxruntime import RapidOCR

    db = Path(data, "catalog.sqlite3")
    if db.is_file():
        conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
        try:
            row = conn.execute("SELECT value FROM settings WHERE key='encoder'").fetchone()
            if row and row[0] != model.name:
                sys.exit("Encoder mismatch. Choose a fresh -DataDirectory and re-ingest.")
        finally:
            conn.close()
    print(f"OmniMind | {model.name} | enrichment={enrichment.name}\nData: {data}", flush=True)
    if action == "check":
        sys.exit(0)
    with socket.socket() as probe:
        probe.bind((host, int(port)))
    kb = KnowledgeBase(Path(data), encoder=model, enricher=enrichment)
    app = create_app(kb)
except ImportError as exc:
    sys.exit(f"Missing Python dependency: {exc}. Install the matching extras in docs/local.md.")
except (ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
    sys.exit(f"OmniMind startup failed: {exc}")

if action == "open":
    import threading
    import time
    import webbrowser
    from urllib.request import ProxyHandler, build_opener

    def open_when_ready():
        opener = build_opener(ProxyHandler({}))
        for _ in range(60):
            try:
                with opener.open(url, timeout=1) as response:
                    if response.status == 200:
                        webbrowser.open(url)
                        return
            except OSError:
                pass
            time.sleep(0.25)

    threading.Thread(target=open_when_ready, daemon=True).start()
print(f"Open {url}  (Ctrl+C to stop)", flush=True)
uvicorn.run(app, host=host, port=int(port), proxy_headers=False, access_log=False)
'@ | & $python @parameters
if ($LASTEXITCODE -ne 0) { throw "OmniMind exited with code $LASTEXITCODE." }
