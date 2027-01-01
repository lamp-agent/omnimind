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
.EXAMPLE
.\scripts\start-local.ps1 -Environment .venv-e5 -E5Path models\e5-omni-7B -E5Stream -RgbImages -CheckOnly
.EXAMPLE
.\scripts\start-local.ps1 -Environment .venv-e5 -Encoder 'e5+gemma' -E5Path models\e5-omni-7B -GemmaPath models\embeddinggemma-2 -Device cuda -E5Stream -RgbImages -CheckOnly
.EXAMPLE
.\scripts\start-local.ps1 -Environment .venv-e5 -E5Path models\e5-omni-7B -E5Stream -E5ResidentLayers 2 -QueryCacheMB 4 -QueryCacheTTL 120 -CheckOnly
.EXAMPLE
.\scripts\start-local.ps1 -VectorCacheMB 64 -VectorSpillMB 256 -CheckOnly
.EXAMPLE
.\scripts\start-local.ps1 -RequestsPerMinute 120 -MaxInflight 4 -MaxUploadMB 64 -Audit -CheckOnly
.EXAMPLE
.\scripts\start-local.ps1 -Environment .venv-e5 -E5Path models\e5-omni-7B -E5Stream -E5DecoderMB 8192 -E5HostMB 4096 -QueryBatchMS 6 -QueryBatchSize 4 -CheckOnly
#>
[CmdletBinding()]
param(
    [string] $Environment,
    [ValidateSet('local', 'gemma+signal', 'e5', 'e5+gemma')]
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
    [switch] $FactReader,
    [ValidateNotNullOrEmpty()]
    [string] $E5Path,
    [switch] $E5Stream,
    # Keep decimals as strings until validation. Binding to [int] can round fractions.
    [ValidatePattern('\A[0-9]{1,5}\z')]
    [string] $E5ResidentLayers,
    [ValidatePattern('\A[0-9]{1,5}\z')]
    [string] $E5DecoderMB,
    [ValidatePattern('\A[0-9]{1,5}\z')]
    [string] $E5HostMB,
    [ValidatePattern('\A[0-9]{1,5}\z')]
    [string] $QueryBatchMS,
    [ValidatePattern('\A[0-9]{1,5}\z')]
    [string] $QueryBatchSize,
    [ValidatePattern('\A[0-9]{1,5}\z')]
    [string] $QueryCacheMB,
    [ValidatePattern('\A[0-9]{1,5}\z')]
    [string] $QueryCacheTTL,
    [ValidatePattern('\A[0-9]{1,5}\z')]
    [string] $CandidateCacheEntries,
    [ValidatePattern('\A[0-9]{1,5}\z')]
    [string] $VectorCacheMB,
    [ValidatePattern('\A[0-9]{1,5}\z')]
    [string] $VectorSpillMB,
    [ValidatePattern('\A[0-9]{1,5}\z')]
    [string] $RequestsPerMinute,
    [ValidatePattern('\A[0-9]{1,5}\z')]
    [string] $MaxInflight,
    [ValidatePattern('\A[0-9]+\z')]
    [string] $MaxUploadMB,
    [switch] $Audit,
    [switch] $RequireExisting
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($RequireExisting -and (-not $PSBoundParameters.ContainsKey('DataDirectory') -or
        [string]::IsNullOrWhiteSpace($DataDirectory))) {
    throw '-RequireExisting requires an explicit -DataDirectory.'
}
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
$dual = $Encoder -eq 'e5+gemma'
if ($E5Path -and $GemmaPath -and -not $dual) {
    throw "Pass -Encoder 'e5+gemma' explicitly to combine -E5Path and -GemmaPath."
}
if (-not $PSBoundParameters.ContainsKey('Encoder')) {
    if ($E5Path) { $Encoder = 'e5' }
    elseif ($GemmaPath) { $Encoder = 'gemma+signal' }
}
if ($Encoder -eq 'e5' -or $dual) {
    if (-not $E5Path) { throw 'Pass -E5Path with the local E5-Omni-7B snapshot.' }
    if ($dual -and -not $GemmaPath) {
        throw "Pass -GemmaPath with -Encoder 'e5+gemma'."
    }
    if (-not $PSBoundParameters.ContainsKey('Device')) { $Device = 'cuda' }
    if ($Device -eq 'cpu') { throw 'E5-Omni requires -Device cuda or cuda:N with BF16 support.' }
    $snapshot = Resolve-OmniMindDirectory $E5Path 'E5-Omni'
    if ($dual) {
        $gemmaSnapshot = Resolve-OmniMindDirectory $GemmaPath 'Gemma'
        $profile = '.omnimind-e5-gemma'
    } else {
        $profile = '.omnimind-e5'
    }
} elseif ($E5Path -or $E5Stream) {
    throw 'Pass -E5Path with -Encoder e5 or omit -Encoder. Only E5 supports -E5Stream.'
} elseif ($Encoder -eq 'gemma+signal') {
    if (-not $GemmaPath) { throw 'Pass -GemmaPath with the local EmbeddingGemma 2 snapshot.' }
    $snapshot = Resolve-OmniMindDirectory $GemmaPath 'Gemma'
    $profile = '.omnimind-gemma-signal'
} else {
    if ($RgbImages) { throw 'Pass -GemmaPath or -E5Path with -RgbImages.' }
    if ($GemmaPath -or $Device -ne 'cpu') {
        throw 'The local encoder uses CPU. Omit -Encoder local when passing -GemmaPath.'
    }
    $snapshot = '-'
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
    $snapshot, $Device.ToLowerInvariant(), $whisper, $ocrMode, $Port, $action,
    $clap, $translation, $fill, $span, $pages, $images)
if ($dual) { $parameters += $gemmaSnapshot }
if ($FactReader) { $parameters += '--fact-reader' }
if ($E5Stream) { $parameters += '--e5-stream' }
if ($PSBoundParameters.ContainsKey('E5DecoderMB')) { $parameters += "--e5-decoder-mb=$E5DecoderMB" }
if ($PSBoundParameters.ContainsKey('E5HostMB')) { $parameters += "--e5-host-mb=$E5HostMB" }
if ($PSBoundParameters.ContainsKey('QueryBatchMS')) { $parameters += "--query-batch-ms=$QueryBatchMS" }
if ($PSBoundParameters.ContainsKey('QueryBatchSize')) { $parameters += "--query-batch-size=$QueryBatchSize" }
if ($PSBoundParameters.ContainsKey('E5ResidentLayers')) { $parameters += "--e5-resident-layers=$E5ResidentLayers" }
if ($PSBoundParameters.ContainsKey('QueryCacheMB')) { $parameters += "--query-cache-mb=$QueryCacheMB" }
if ($PSBoundParameters.ContainsKey('QueryCacheTTL')) { $parameters += "--query-cache-ttl=$QueryCacheTTL" }
if ($PSBoundParameters.ContainsKey('CandidateCacheEntries')) { $parameters += "--candidate-cache-entries=$CandidateCacheEntries" }
if ($PSBoundParameters.ContainsKey('VectorCacheMB')) { $parameters += "--vector-cache-mb=$VectorCacheMB" }
if ($PSBoundParameters.ContainsKey('VectorSpillMB')) { $parameters += "--vector-spill-mb=$VectorSpillMB" }
if ($PSBoundParameters.ContainsKey('RequestsPerMinute')) { $parameters += "--requests-per-minute=$RequestsPerMinute" }
if ($PSBoundParameters.ContainsKey('MaxInflight')) { $parameters += "--max-inflight=$MaxInflight" }
if ($PSBoundParameters.ContainsKey('MaxUploadMB')) { $parameters += "--max-upload-mb=$MaxUploadMB" }
if ($Audit) { $parameters += '--audit' }
if ($RequireExisting) { $parameters += '--require-existing' }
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
(source, data, encoder, snapshot, device, whisper, ocr, port, action,
 clap, translation, fill, span, pages, images, *options) = sys.argv[1:]
sys.path.insert(0, source)
token = os.environ.pop("OMNIMIND_TOKEN", None)
keep = {"OMNIMIND_ACCESS_FILE", "OMNIMIND_TENANT", "OMNIMIND_MAX_UPLOAD_MB"}
dual = encoder == "e5+gemma"
if dual:
    if not options or not Path(options[0]).is_absolute():
        sys.exit("Pass -GemmaPath with -Encoder 'e5+gemma'.")
    gemma_snapshot = options.pop(0)
e5 = encoder == "e5" or dual
neural = e5 or encoder == "gemma+signal"
limits = {
    "--e5-decoder-mb": ("-E5DecoderMB", 65536),
    "--e5-host-mb": ("-E5HostMB", 65536),
    "--query-batch-ms": ("-QueryBatchMS", 8),
    "--query-batch-size": ("-QueryBatchSize", 8),
    "--e5-resident-layers": ("-E5ResidentLayers", 28),
    "--query-cache-mb": ("-QueryCacheMB", 256),
    "--query-cache-ttl": ("-QueryCacheTTL", 86400),
    "--candidate-cache-entries": ("-CandidateCacheEntries", 1024),
    "--vector-cache-mb": ("-VectorCacheMB", 65536),
    "--vector-spill-mb": ("-VectorSpillMB", 65536),
    "--requests-per-minute": ("-RequestsPerMinute", 60000),
    "--max-inflight": ("-MaxInflight", 4096),
}
parsed = {}
for option in options:
    name, separator, value = option.partition("=")
    if name in parsed:
        sys.exit("Duplicate launcher option.")
    if name in limits:
        flag, maximum = limits[name]
        minimum = 2 if name == "--query-batch-size" else 0
        if not re.fullmatch(r"[0-9]{1,5}", value) or not minimum <= int(value) <= maximum:
            sys.exit(f"{flag} requires an integer from {minimum} to {maximum}.")
        parsed[name] = int(value)
    elif name == "--max-upload-mb":
        if not re.fullmatch(r"[0-9]+", value):
            sys.exit("-MaxUploadMB requires a positive integer.")
        parsed[name] = value
    elif not separator and name in {"--fact-reader", "--e5-stream", "--audit", "--require-existing"}:
        parsed[name] = True
    else:
        sys.exit("Unexpected launcher options.")
fact = "--fact-reader" in parsed
stream = "--e5-stream" in parsed
resident = parsed.get("--e5-resident-layers", 0)
decoder_mb = parsed.get("--e5-decoder-mb", 0)
host_mb = parsed.get("--e5-host-mb", 0)
batch_ms = parsed.get("--query-batch-ms", 0)
batch_size = parsed.get("--query-batch-size", 4)
cache_mb = parsed.get("--query-cache-mb", 4 if neural else 0)
cache_ttl = parsed.get("--query-cache-ttl", 300)
candidate_entries = parsed.get("--candidate-cache-entries", 0)
vector_mb = parsed.get("--vector-cache-mb", 64)
spill_mb = parsed.get("--vector-spill-mb", 0)
rate = parsed.get("--requests-per-minute", 0)
inflight = parsed.get("--max-inflight", 0)
audit = "--audit" in parsed
require_existing = "--require-existing" in parsed
# Keep the existing upload setting when no explicit override was supplied.
# Reject invalid values before opening the catalog, even during preflight.
try:
    upload_mb = int(parsed.get("--max-upload-mb", os.getenv("OMNIMIND_MAX_UPLOAD_MB", "512")))
    if upload_mb < 1:
        raise ValueError
except ValueError:
    sys.exit("-MaxUploadMB or OMNIMIND_MAX_UPLOAD_MB must be a positive integer.")
if decoder_mb and (not stream or resident):
    sys.exit("-E5DecoderMB requires -E5Stream and no fixed resident layers.")
if host_mb and not stream:
    sys.exit("Nonzero -E5HostMB requires -E5Stream.")
if batch_ms and not (neural and cache_mb and cache_ttl):
    sys.exit("-QueryBatchMS needs a local neural encoder and an enabled query cache.")
if resident and not stream:
    sys.exit("Nonzero -E5ResidentLayers requires -E5Stream.")
if stream and not e5:
    sys.exit("-E5Stream requires -E5Path.")
if e5 and (snapshot == "-" or not re.fullmatch(r"cuda(?::[0-9]+)?", device)):
    sys.exit("E5-Omni requires -E5Path and -Device cuda or cuda:N.")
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
                  OMNIMIND_QUERY_CACHE_MB=str(cache_mb), OMNIMIND_QUERY_CACHE_TTL=str(cache_ttl),
                  OMNIMIND_CANDIDATE_CACHE_ENTRIES=str(candidate_entries),
                  OMNIMIND_QUERY_BATCH_MS=str(batch_ms), OMNIMIND_QUERY_BATCH_SIZE=str(batch_size),
                  OMNIMIND_CACHE_MB=str(vector_mb), OMNIMIND_VECTOR_SPILL_MB=str(spill_mb),
                  OMNIMIND_REQUESTS_PER_MINUTE=str(rate), OMNIMIND_MAX_INFLIGHT=str(inflight),
                  OMNIMIND_AUDIT="1" if audit else "0",
                  HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
if "--max-upload-mb" in parsed:
    os.environ["OMNIMIND_MAX_UPLOAD_MB"] = str(upload_mb)
if e5:
    os.environ.update(OMNIMIND_E5_PATH=snapshot, OMNIMIND_E5_DEVICE=device)
    if stream:
        os.environ["OMNIMIND_E5_STREAM"] = "1"
        os.environ["OMNIMIND_E5_RESIDENT_LAYERS"] = str(resident)
        os.environ["OMNIMIND_E5_DECODER_MB"] = str(decoder_mb)
        os.environ["OMNIMIND_E5_HOST_MB"] = str(host_mb)
    if dual:
        os.environ.update(OMNIMIND_GEMMA_PATH=gemma_snapshot, OMNIMIND_GEMMA_DEVICE=device,
                          OMNIMIND_GEMMA_DTYPE="bfloat16", OMNIMIND_GEMMA_BATCH_SIZE="4")
else:
    os.environ["OMNIMIND_GEMMA_DEVICE"] = device
    if encoder == "gemma+signal":
        os.environ["OMNIMIND_GEMMA_PATH"] = snapshot
if images == "rgb" and neural:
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


def existing_catalog_identity(db):
    if not db.is_file() or not (info := db.stat()).st_size:
        sys.exit("-RequireExisting needs a non-empty catalog.sqlite3 in -DataDirectory.")
    return info.st_dev, info.st_ino


def require_packages(*names):
    # Package discovery avoids importing torch or initializing a device during E5 preflight.
    from importlib.util import find_spec

    missing = [name for name in names if find_spec(name) is None]
    if missing:
        raise ImportError(", ".join(missing))


def check_snapshot(label, directory, files):
    for filename in files:
        path = Path(directory, filename)
        if not path.is_file() or not path.stat().st_size:
            sys.exit(f"Incomplete {label} snapshot, missing or empty {filename}")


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
    db = Path(data, "catalog.sqlite3")
    if require_existing:
        original_catalog = existing_catalog_identity(db)
    from omnimind.http_runtime import run_server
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
    e5_check = e5 and action == "check"
    if e5_check:
        # Use the expected index identity for read-only comparisons only.
        # A serving or indexing process always constructs the real, verified encoder.
        from omnimind.e5 import NAME, _FILES

        check_snapshot("E5-Omni", snapshot, _FILES)
        encoder_name = NAME
        if dual:
            from omnimind._embeddings.dual import dual_name
            from omnimind.gemma import GemmaEncoder, _SNAPSHOT

            # Construction hashes Gemma's local snapshot without loading the model.
            check_snapshot("EmbeddingGemma 2", gemma_snapshot, _SNAPSHOT)
            encoder_name = dual_name(GemmaEncoder().name)
        print("E5 preflight checks file presence and package availability only. "
              "E5 checksums, CUDA and BF16 support not checked.", flush=True)
    if e5:
        require_packages("torch", "torchvision", "transformers", "safetensors", "librosa")
        print(f"E5-Omni | device={device} | streaming={'on' if stream else 'off'}", flush=True)
        if stream and decoder_mb:
            print(f"E5 decoder budget: {decoder_mb} MiB | Layers chosen on first load.", flush=True)
        elif stream:
            print(f"E5 resident layers: {resident}/28 | More layers use more GPU memory.", flush=True)
        if host_mb:
            print(f"E5 host cache budget: {host_mb} MiB | Streamed decoder weights in RAM.", flush=True)
        if dual:
            print(f"EmbeddingGemma 2 | device={device} | dtype=bfloat16 | batch=4", flush=True)
    if span != "-":
        if e5_check:
            require_packages("onnxruntime", "tokenizers")
        else:
            from onnxruntime import InferenceSession
            from tokenizers import Tokenizer
        from omnimind.answer import reader_mode
        from omnimind.span_model import verify_span_model

        # Check imports and pinned files without opening an inference session.
        print(f"Answer reader: {reader_mode()} | {verify_span_model()} | {span}", flush=True)
    elif fact:
        from omnimind.answer import reader_mode

        print(f"Answer reader: {reader_mode()} | Local model connectivity not checked.", flush=True)
    if not e5_check:
        model = Encoder()  # Validate and hash the selected snapshot once.
        encoder_name = model.name
    enrichment = Enricher()
    if encoder == "gemma+signal":
        import torch
        from transformers import EmbeddingGemma2Model, EmbeddingGemma2Processor
        if device.startswith("cuda"):
            index = int(device.partition(":")[2] or "0")
            if not torch.cuda.is_available() or index >= torch.cuda.device_count():
                sys.exit("CUDA device unavailable. Try -Device cpu or check your PyTorch build.")
    if whisper != "-":
        if e5_check:
            require_packages("faster_whisper")
        else:
            from faster_whisper import WhisperModel
    if ocr != "0":
        if e5_check:
            require_packages("rapidocr_onnxruntime")
        else:
            from rapidocr_onnxruntime import RapidOCR

    print(f"OmniMind | {encoder_name} | enrichment={enrichment.name}\nData: {data}", flush=True)
    if batch_ms:
        print(f"Text query grouping: up to {batch_size} in {batch_ms} ms.", flush=True)
    cache_enabled = cache_mb > 0 and cache_ttl > 0
    print(f"Text query cache: {'on' if cache_enabled else 'off'} | "
          f"{cache_mb} MiB | TTL {cache_ttl} s"
          + (" | Vector budget excludes bookkeeping." if cache_enabled else ""), flush=True)
    if candidate_entries:
        print(f"Candidate cache: {candidate_entries if cache_ttl else 0} entries | TTL {cache_ttl} s", flush=True)
    print(f"Indexed vectors: RAM {vector_mb} MiB | Temporary disk {spill_mb} MiB", flush=True)
    print(f"Per grant: requests/min {rate or 'off'} | In flight {inflight or 'off'}", flush=True)
    print(f"Upload limit: {upload_mb} MiB/file | Audit: {'on' if audit else 'off'}", flush=True)
    if neural:
        print(f"Image input: {images}", flush=True)
        if images == "rgb":
            print("Reimport existing images under the same source to use RGB. Old citations remain valid.", flush=True)
    if clap != "-":
        if not e5_check:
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
        if e5_check:
            require_packages("onnxruntime", "sentencepiece")
        else:
            import onnxruntime
            from sentencepiece import SentencePieceProcessor
        from omnimind.translation import _verified_directory

        print(f"Chinese sound queries: OPUS-MT | {_verified_directory()}", flush=True)

    missing = False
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
    if require_existing or db.is_file():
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
            if require_existing:
                # Use the same read-only layout checks as a pre-upgrade backup.
                from omnimind.recovery import _schema
                _schema(conn)
            row = conn.execute("SELECT value FROM settings WHERE key='encoder'").fetchone()
            if row and row[0] != encoder_name:
                sys.exit("Encoder mismatch. Choose a fresh -DataDirectory and re-ingest.")
            if pages == "yes" and who is not None:
                ready, total = page_coverage(conn, who, encoder_name)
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
    # A directory may have been unmounted during model checks or the port probe.
    if require_existing and existing_catalog_identity(db) != original_catalog:
        sys.exit("The selected catalog changed during startup. Check -DataDirectory and retry.")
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
run_server(app, host=host, port=int(port))
'@ | & $python @parameters
if ($LASTEXITCODE -ne 0) { throw "OmniMind exited with code $LASTEXITCODE." }
