#Requires -Version 5.1
<#
.SYNOPSIS
Start a single offline OmniMind workspace on 127.0.0.1.
.EXAMPLE
.\scripts\start-local.ps1 -OpenBrowser
.EXAMPLE
.\scripts\start-local.ps1 -IndexPages -CheckOnly
.EXAMPLE
.\scripts\start-local.ps1 -Environment .venv-neural -GemmaPath models\embeddinggemma-2 -RgbImages -CheckOnly
.EXAMPLE
.\scripts\start-local.ps1 -Environment 'D:\envs\knowledge' -GemmaPath 'D:\models\embeddinggemma-2' -Device cuda -Ocr
.EXAMPLE
.\scripts\start-local.ps1 -Environment .venv-neural -GemmaPath models\embeddinggemma-2 -ClapPath models\clap-htsat-unfused -TranslationPath models\opus-mt-zh-en -CheckOnly
.EXAMPLE
.\scripts\start-local.ps1 -Environment .venv-neural -SpanPath models\tinyroberta-squad2 -CheckOnly
.EXAMPLE
.\scripts\start-local.ps1 -FactReader -CheckOnly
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
    [string] $ClapPath,
    [string] $TranslationPath,
    [switch] $IndexAudio,
    [switch] $Ocr,
    [switch] $OcrFrames,
    [string] $DataDirectory,
    [ValidateRange(1, 65535)]
    [int] $Port = 8765,
    [switch] $CheckOnly,
    [switch] $OpenBrowser,
    [ValidateNotNullOrEmpty()]
    [string] $SpanPath,
    [switch] $IndexPages,
    [switch] $RgbImages,
    [switch] $FactReader
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = (Get-Item -LiteralPath (Join-Path $PSScriptRoot '..')).FullName
$source = Join-Path $root 'src'
if (-not $Environment) { $Environment = Join-Path $root '.venv' }
if ($FactReader -and $SpanPath) { throw 'Choose either -FactReader or -SpanPath.' }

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
    if ($RgbImages) { throw 'Pass -GemmaPath with -RgbImages and use the gemma+signal encoder.' }
    if ($GemmaPath -or $Device -ne 'cpu') {
        throw 'The local encoder uses CPU. Omit -Encoder local when passing -GemmaPath.'
    }
    $gemma = '-'
    $profile = '.omnimind-local'
}
$whisper = if ($WhisperPath) { Resolve-OmniMindDirectory $WhisperPath 'Whisper' } else { '-' }
if (($TranslationPath -or $IndexAudio) -and -not $ClapPath) {
    throw 'Pass -ClapPath when using -TranslationPath or -IndexAudio.'
}
$clap = if ($ClapPath) { Resolve-OmniMindDirectory $ClapPath 'CLAP' } else { '-' }
$translation = if ($TranslationPath) { Resolve-OmniMindDirectory $TranslationPath 'Translation' } else { '-' }
$span = if ($SpanPath) { Resolve-OmniMindDirectory $SpanPath 'Span reader' } else { '-' }
$fill = if ($IndexAudio -and -not $CheckOnly) { 'yes' } else { 'no' }
$pages = if ($IndexPages) { 'yes' } else { 'no' }
$images = if ($RgbImages) { 'rgb' } else { 'jpeg' }
$ocrMode = if ($OcrFrames) { 'frames' } elseif ($Ocr) { '1' } else { '0' }
$action = if ($CheckOnly) { 'check' } elseif ($OpenBrowser) { 'open' } else { 'serve' }
if (-not $DataDirectory) { $DataDirectory = Join-Path $root $profile }
$data = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DataDirectory)
if (Test-Path -LiteralPath $data -PathType Leaf) { throw 'DataDirectory must be a directory.' }

# Only the child gets these settings. Pass values as arguments, never as executable text.
$parameters = @('-I', '-B', '-X', 'utf8', '-', $source, $data, $Encoder.ToLowerInvariant(),
    $gemma, $Device.ToLowerInvariant(), $whisper, $ocrMode, $Port, $action,
    $clap, $translation, $fill, $span, $pages, $images)
if ($FactReader) { $parameters += '--fact-reader' }
@'
import os
import re
import socket
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit("OmniMind needs Python 3.11 or later.")
(source, data, encoder, gemma, device, whisper, ocr, port, action,
 clap, translation, fill, span, pages, images, *options) = sys.argv[1:]
sys.path.insert(0, source)
token = os.environ.pop("OMNIMIND_TOKEN", None)
keep = {"OMNIMIND_ACCESS_FILE", "OMNIMIND_TENANT", "OMNIMIND_MAX_UPLOAD_MB"}
fact = options == ["--fact-reader"]
if options and not fact:
    sys.exit("Unexpected launcher options.")
if fact:
    if span != "-":
        sys.exit("Choose either -FactReader or -SpanPath.")
    endpoint = re.fullmatch(
        r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/v1/chat/completions",
        os.environ.get("OMNIMIND_ANSWER_URL", ""),
    )
    if not endpoint or int(endpoint[1]) > 65535:
        sys.exit("Set OMNIMIND_ANSWER_URL to http://127.0.0.1:<port>/v1/chat/completions (port 1..65535).")
    if int(endpoint[1]) == int(port):
        sys.exit("OMNIMIND_ANSWER_URL must use a different port from -Port.")
    if not os.environ.get("OMNIMIND_ANSWER_MODEL", "").strip():
        sys.exit("Set OMNIMIND_ANSWER_MODEL to the local model alias.")
    # Model settings stay in the child environment, never in argv or startup logs.
    keep.update({"OMNIMIND_ANSWER_URL", "OMNIMIND_ANSWER_MODEL", "OMNIMIND_ANSWER_API_KEY"})
for name in list(os.environ):
    if name.startswith("OMNIMIND_") and name not in keep:
        del os.environ[name]
os.environ.update(OMNIMIND_HOME=data, OMNIMIND_ENCODER=encoder, OMNIMIND_OCR=ocr,
                  OMNIMIND_GEMMA_DEVICE=device, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
if gemma != "-":
    os.environ["OMNIMIND_GEMMA_PATH"] = gemma
    if images == "rgb":
        os.environ["OMNIMIND_IMAGE_INPUT"] = "rgb"
if whisper != "-":
    os.environ["OMNIMIND_ASR_MODEL"] = whisper
if clap != "-":
    os.environ.update(OMNIMIND_AUDIO_MODE="hybrid", OMNIMIND_CLAP_PATH=clap)
if translation != "-":
    os.environ["OMNIMIND_TRANSLATION_PATH"] = translation
if span != "-":
    os.environ.update(OMNIMIND_ANSWER_READER="span", OMNIMIND_SPAN_PATH=span)
elif fact:
    os.environ["OMNIMIND_ANSWER_READER"] = "fact"


def missing_audio(conn, who, fingerprint):
    # Older catalogs have no sound table. Inspect only current, authorized media.
    from omnimind.storage import JOIN, scope

    where, args = scope(who)
    if conn.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='audio_vectors'").fetchone():
        where += " AND NOT EXISTS (SELECT 1 FROM audio_vectors a WHERE a.seq=c.seq AND a.encoder=?)"
        args.append(fingerprint)
    return conn.execute(
        f"SELECT 1 FROM {JOIN} WHERE {where} AND c.modality IN ('audio','video') LIMIT 1", args
    ).fetchone() is not None


def page_coverage(conn, who, encoder):
    # Match the page indexer's immutable first passage and the search API's scope.
    from omnimind.storage import JOIN, scope

    where, args = scope(who)
    first = f"""SELECT c.seq FROM {JOIN} WHERE {where}
        AND d.modality='pdf' AND c.modality='pdf' AND c.page IS NOT NULL
        AND NOT EXISTS (
            SELECT 1 FROM chunks t WHERE t.doc=c.doc AND t.modality='pdf'
            AND t.page=c.page AND t.pos<c.pos
        )"""
    if not conn.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='page_vectors'").fetchone():
        return 0, conn.execute(f"SELECT count(*) FROM ({first})", args).fetchone()[0]
    return conn.execute(
        f"""WITH pages AS ({first}) SELECT count(v.seq),count(*) FROM pages
        LEFT JOIN page_vectors v ON v.seq=pages.seq AND v.encoder=?""", [*args, encoder]
    ).fetchone()


def check_scope():
    if access.authorize(token) != who:
        raise PermissionError("The indexing grant changed. Check the scope before retrying.")


class IndexingCatalog:
    """Revalidate access after inference and before each page or audio batch commits."""
    def __init__(self, kb):
        self.kb = kb

    def __getattr__(self, name):
        return getattr(self.kb, name)

    @contextmanager
    def connection(self, write=False):
        with self.kb.connection(write=write) as conn:
            check_scope()
            yield conn
            if write:
                check_scope()  # Raising here rolls back this transaction.


host = "127.0.0.1"
url = f"http://{host}:{port}/"
try:
    import uvicorn
    from omnimind.config import Access
    from omnimind.core import KnowledgeBase
    from omnimind.embeddings import Encoder
    from omnimind.enrich import Enricher
    from omnimind.server import create_app

    access = Access()
    who = None
    flags = [flag for flag, enabled in (("-IndexAudio", fill), ("-IndexPages", pages)) if enabled == "yes"]
    indexing = action != "check" and bool(flags)
    if (clap != "-" or pages == "yes") and (access.local or token or indexing):
        who = access.authorize(token)
        if indexing and not who.write:
            sys.exit(f"{' '.join(flags)} requires a write grant for this library.")
    if span != "-":
        from onnxruntime import InferenceSession
        from tokenizers import Tokenizer
        from omnimind.answer import reader_mode
        from omnimind.span_model import verify_span_model

        # Check imports and pinned files without opening an inference session.
        print(f"Answer reader: {reader_mode()} | {verify_span_model()} | {span}", flush=True)
    elif fact:
        from omnimind.answer import reader_mode

        print(f"Answer reader: {reader_mode()} | Local model connectivity not checked.", flush=True)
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

    print(f"OmniMind | {model.name} | enrichment={enrichment.name}\nData: {data}", flush=True)
    if gemma != "-":
        print(f"Image input: {images}", flush=True)
        if images == "rgb":
            print("Reimport existing images under the same source to use RGB. Old citations remain valid.", flush=True)
    if clap != "-":
        import librosa
        import safetensors
        import torch
        from transformers import ClapFeatureExtractor, ClapModel, RobertaTokenizer
        from omnimind.clap import ClapEncoder

        fingerprint = ClapEncoder().name  # Fingerprint only. Weights stay unloaded.
        print(f"Audio: hybrid | {fingerprint}\nOMNIMIND_CLAP_PATH={clap}", flush=True)
        if who is not None:
            print(f"Audio scope: tenant={who.tenant!r}, collections={sorted(who.collections)!r}", flush=True)
    if translation != "-":
        import onnxruntime
        from sentencepiece import SentencePieceProcessor
        from omnimind.translation import _verified_directory

        print(f"Chinese sound queries: OPUS-MT | {_verified_directory()}", flush=True)

    missing = False
    db = Path(data, "catalog.sqlite3")
    if indexing and not db.is_file():
        sys.exit(f"{' '.join(flags)} requires an existing catalog. Check -DataDirectory.")
    if who is not None:
        check_scope()  # Model fingerprinting may have outlived the original grant.
    if pages == "yes":
        if who is None:
            print("PDF page coverage not checked. Set OMNIMIND_TOKEN for a protected tenant.", flush=True)
        else:
            print(f"PDF scope: tenant={who.tenant!r}, collections={sorted(who.collections)!r}, "
                  f"write={who.write}", flush=True)
            if not db.is_file():
                print("No catalog yet. Import PDFs before running -IndexPages.", flush=True)
    if db.is_file():
        uri = db.as_uri() + "?mode=ro"
        if action == "check":
            # mode=ro alone can create WAL sidecars. Immutable reads ignore pending changes.
            for suffix in ("-wal", "-journal"):
                log = db.with_name(db.name + suffix)
                if log.is_file() and log.stat().st_size:
                    sys.exit("Pending SQLite journal. Close the active writer and retry -CheckOnly.")
            uri += "&immutable=1"
        conn = sqlite3.connect(uri, uri=True)
        try:
            row = conn.execute("SELECT value FROM settings WHERE key='encoder'").fetchone()
            if row and row[0] != model.name:
                sys.exit("Encoder mismatch. Choose a fresh -DataDirectory and re-ingest.")
            if pages == "yes" and who is not None:
                ready, total = page_coverage(conn, who, model.name)
                print(f"PDF pages indexed: {ready}/{total} for the active encoder.", flush=True)
            if clap != "-" and who is not None:
                missing = missing_audio(conn, who, fingerprint)
            elif clap != "-":
                print("Audio coverage not checked. Set OMNIMIND_TOKEN to check a protected tenant. "
                      "Use omnimind audio-index with a write grant for each incomplete scope.", flush=True)
        finally:
            conn.close()
    if missing and fill != "yes":
        sys.exit(
            f"Audio coverage incomplete for tenant {who.tenant!r}. No backfill performed.\n"
            f"Run omnimind audio-index with OMNIMIND_HOME={data}, OMNIMIND_CLAP_PATH={clap} "
            f"and OMNIMIND_TENANT={who.tenant} (or a matching write grant).\n"
            "Alternatively repeat this PowerShell launch with -IndexAudio and without -CheckOnly. "
            "See docs/local.md."
        )
    if action == "check":
        sys.exit(0)
    with socket.socket() as probe:
        probe.bind((host, int(port)))
    if indexing:
        check_scope()
    kb = KnowledgeBase(Path(data), encoder=model, enricher=enrichment)
    if indexing:
        catalog = IndexingCatalog(kb)
    if missing:
        if kb.sound.encoder.name != fingerprint:
            sys.exit("The CLAP snapshot changed. Recheck the model before indexing.")
        print("Indexing missing or outdated sound vectors for the displayed scope...", flush=True)
        report = kb.sound.fill(catalog, who)
        print(f"Indexed {report['indexed']} sound windows.", flush=True)
        with catalog.connection() as conn:
            if missing_audio(conn, who, kb.sound.encoder.name):
                sys.exit("Audio coverage changed during indexing. Retry with -IndexAudio.")
    if pages == "yes":
        from omnimind.page_index import build_page_index

        print("Indexing current PDF pages for the displayed scope...", flush=True)
        report = build_page_index(catalog, who)
        with catalog.connection() as conn:
            ready, total = page_coverage(conn, who, model.name)
        print(f"PDF pages indexed: {ready}/{total}. Added {report['indexed']}, "
              f"reused {report['reused']}.", flush=True)
        if ready != total:
            print("PDF coverage changed during indexing. Retry with -IndexPages.", flush=True)
    if indexing:
        check_scope()
        del catalog
    del token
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
