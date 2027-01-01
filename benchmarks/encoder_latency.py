"""Time a real text encoder and catalog under serial and concurrent search."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import statistics
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np

from .scale import _counters

# One genuine subtitle file fits an eight-item ingestion batch. The labels below
# are diagnostics for this synthetic fixture, never a retrieval leaderboard.
_CUES = (
    (
        "前台办理访客登记，请携带有效证件。",
        "来公司参观需要带什么？",
        "访客如何登记？",
        "身份证明要在哪里出示？",
    ),
    (
        "会议室的投影仪使用 HDMI 线连接笔记本电脑。",
        "电脑如何连接会议室投影？",
        "投影设备用什么接口？",
        "Which cable connects the projector to a laptop?",
    ),
    (
        "研发部每周四下午三点开例会。",
        "研发团队每周几开会？",
        "例会是什么时候？",
        "When does the engineering group meet?",
    ),
    (
        "包裹送达后由收发室统一保管两天。",
        "快递代收可以放多久？",
        "包裹寄存的期限是多少？",
        "How long will the mailroom hold a delivery?",
    ),
    (
        "打印机缺纸时，将 A4 纸装入下层纸盒。",
        "没有纸了怎么继续打印？",
        "A4 纸应该放哪儿？",
        "Which tray takes office paper?",
    ),
    (
        "食堂午餐供应时间为十一点半至下午一点。",
        "公司中午什么时候开饭？",
        "午餐供应到几点？",
        "What are the cafeteria lunch hours?",
    ),
    (
        "出差结束后，报销单需要提交给财务部。",
        "差旅费用应该找谁报销？",
        "出差结束后向哪个部门提交单据？",
        "Who processes business travel expenses?",
    ),
    (
        "新员工培训录像保存在学习中心，字幕可切换为中英文。",
        "哪里可以回看入职培训？",
        "学习中心的录像支持哪些字幕？",
        "Where can a new hire find the training video?",
    ),
)
_FIRST = (5, "请问员工餐厅在哪几个小时营业？")
_BURST = (2, "研发例会安排在星期几几点钟？")
_FRESH = tuple((i, row[j]) for j in (1, 2, 3) for i, row in enumerate(_CUES))
_PROTOCOL = "omnimind-encoder-latency-v1"
_RESIDENCY = ("resident_layers", "decoder_budget_mb", "host_layers", "host_budget_mb")


def _digest(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _subtitle():
    return "\n\n".join(
        f"{i + 1}\n00:00:{3 * i:02},000 --> 00:00:{3 * i + 2:02},000\n{text}"
        for i, (text, *_) in enumerate(_CUES)
    )


def _configure(opts):
    if opts.cuda_limit_percent is not None and (
        opts.device != "cuda" or not 1 <= opts.cuda_limit_percent <= 100
    ):
        raise ValueError("--cuda-limit-percent needs CUDA and an integer from 1 to 100")
    if not 0 <= opts.host_mb <= 65536 or not 0 <= opts.decoder_mb <= 65536:
        raise ValueError("--host-mb and --decoder-mb must be between 0 and 65536 MiB")
    if opts.decoder_mb and opts.resident:
        raise ValueError("Choose either --decoder-mb or --resident")
    env = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
    env.update(
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_PROGRESS_BARS="1",
        OMNIMIND_ENCODER=opts.encoder,
        OMNIMIND_AUDIO_MODE="off",
        OMNIMIND_OCR="0",
        OMNIMIND_QUERY_CACHE_MB=str(opts.cache_mb),
        OMNIMIND_QUERY_CACHE_TTL="86400",
        OMNIMIND_QUERY_BATCH_SIZE="4",
        OMNIMIND_QUERY_BATCH_MS=str(opts.batch_ms),
    )
    if opts.gemma_dtype and "gemma" not in opts.encoder:
        raise ValueError("A Gemma numeric format needs a Gemma encoder")
    if "gemma" in opts.encoder:
        if not opts.gemma or not opts.gemma.is_dir():
            raise ValueError("Provide a local --gemma directory")
        env.update(
            OMNIMIND_GEMMA_PATH=str(opts.gemma.resolve()),
            OMNIMIND_GEMMA_DEVICE=opts.device,
            OMNIMIND_GEMMA_DTYPE=opts.gemma_dtype or "bfloat16",
            OMNIMIND_GEMMA_BATCH_SIZE="4",
        )
    if "e5" in opts.encoder:
        if not opts.e5 or not opts.e5.is_dir() or opts.device != "cuda":
            raise ValueError("E5 needs --device cuda and a local --e5 directory")
        env.update(
            OMNIMIND_E5_PATH=str(opts.e5.resolve()),
            OMNIMIND_E5_DEVICE="cuda",
            OMNIMIND_E5_STREAM="1",
            OMNIMIND_E5_RESIDENT_LAYERS=str(opts.resident),
            OMNIMIND_E5_DECODER_MB=str(opts.decoder_mb),
            OMNIMIND_E5_HOST_MB=str(opts.host_mb),
        )
    elif opts.resident or opts.decoder_mb or opts.host_mb:
        raise ValueError("Decoder memory settings apply to E5 only")
    if opts.encoder == "local" and opts.device != "cpu":
        raise ValueError("The lightweight encoder runs on CPU")
    if opts.batch_ms and (not opts.cache_mb or opts.encoder == "local"):
        raise ValueError("Batch requests need a cached neural profile")
    return env


def _configure_cuda(torch, percent):
    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise RuntimeError("CUDA with bfloat16 support is required")
    if percent is not None:
        torch.cuda.set_per_process_memory_fraction(percent / 100, 0)
    torch.cuda.reset_peak_memory_stats()
    return dict(
        gpu=torch.cuda.get_device_name(),
        cuda=torch.version.cuda,
        gpu_device_bytes=torch.cuda.get_device_properties(0).total_memory,
    )


def _residency(opts, encoder):
    # The E5 backend chooses the actual layer counts during its first successful load.
    if "e5" not in opts.encoder:
        return dict.fromkeys(_RESIDENCY, 0)
    backend = encoder._backend
    e5 = backend.e5 if opts.encoder == "e5+gemma" else backend
    if e5.host_mb != opts.host_mb:
        raise RuntimeError("Unexpected E5 host budget")
    return dict(
        resident_layers=e5.resident_layers,
        decoder_budget_mb=opts.decoder_mb,
        host_layers=e5.host_layers,
        host_budget_mb=e5.host_mb,
    )


def _resources(torch, cuda):
    read, write, rss = _counters()
    report = dict(read_bytes=read, written_bytes=write, peak_rss_bytes=rss)
    if cuda:
        report.update(
            gpu_allocated_bytes=torch.cuda.memory_allocated(),
            peak_gpu_bytes=torch.cuda.max_memory_allocated(),
            peak_gpu_reserved_bytes=torch.cuda.max_memory_reserved(),
        )
    return report


def _elapsed(start):
    return round((time.perf_counter() - start) * 1000, 4)


def _agreement(serial, parallel, left, right):
    if (
        not serial
        or serial.keys() != parallel.keys()
        or len(left) != len(serial)
        or len(right) != len(serial)
    ):
        raise RuntimeError("Mismatched queries in numerical comparison")
    cosines = []
    delta = 0.0
    for text, vec in serial.items():
        a, b = vec.astype(np.float64), parallel[text].astype(np.float64)
        delta = max(delta, float(np.abs(a - b).max()))
        cosines.append(float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))))
    return dict(
        min_cosine=round(min(cosines), 9),
        mean_cosine=round(statistics.mean(cosines), 9),
        max_abs_error=round(delta, 9),
        changed_top1=sum(x[0] != y[0] for x, y in zip(left, right, strict=True)),
        changed_rankings=sum(x != y for x, y in zip(left, right, strict=True)),
    )


class _Search:
    def __init__(self, kb, who, opts):
        self.kb, self.who, self.opts = kb, who, opts
        self.calls = []
        self.vectors = {}
        original = kb.encoder.encode

        def encode(rows):
            result = original(rows)
            self.calls.append(len(rows))
            for row, vec in zip(rows, result, strict=True):
                self.vectors[row.text] = vec.copy()
            return result

        kb.encoder.encode = encode

    def _one(self, row, barrier):
        expected, query = row
        if barrier:
            barrier.wait(timeout=120)
        start = time.perf_counter()
        hits = self.kb.search(self.who, query, collection="office", mode=self.opts.mode, limit=5)
        elapsed = _elapsed(start)
        ranks = [hit["pos"] for hit in hits]
        if not hits or len(set(ranks)) != len(ranks) or not set(ranks) <= set(range(len(_CUES))):
            raise RuntimeError("Check the encoder and the subtitle fixture")
        return elapsed, ranks, [h["score"] for h in hits], expected

    def measure(self, panel, workers=1):
        if not panel or len(panel) % workers:
            raise ValueError("Choose complete worker groups")
        self.calls.clear()
        self.vectors.clear()
        rows = []
        start = time.perf_counter()
        cpu = time.process_time()
        if workers == 1:
            rows = [self._one(item, None) for item in panel]
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for index in range(0, len(panel), workers):
                    gate = threading.Barrier(workers)
                    group = panel[index : index + workers]
                    futures = [pool.submit(self._one, item, gate) for item in group]
                    rows.extend(task.result() for task in futures)
        wall = _elapsed(start)
        cpu_ms = round((time.process_time() - cpu) * 1000, 4)
        latency = sorted(r[0] for r in rows)
        return dict(
            workers=workers,
            calls=len(rows),
            model_calls=len(self.calls),
            encoded_rows=sum(self.calls),
            max_batch=max(self.calls, default=0),
            wall_ms=wall,
            cpu_ms=cpu_ms,
            p50_ms=round(statistics.median(latency), 4),
            p95_ms=latency[math.ceil(len(rows) * 0.95) - 1],
            first_choices_correct=sum(r[1][0] == r[3] for r in rows),
            rankings=[r[1] for r in rows],
            scores_sha256=_digest([r[2] for r in rows]),
            latencies_ms=[r[0] for r in rows],
        )


def run(opts):
    from omnimind import __version__
    from omnimind.core import KnowledgeBase
    from omnimind.types import Principal

    cuda = opts.device == "cuda"
    torch = None
    with (
        patch.dict(os.environ, _configure(opts), clear=True),
        tempfile.TemporaryDirectory() as directory,
    ):
        root = Path(directory)
        metadata = {}
        if opts.encoder != "local":
            import torch

            if cuda:
                metadata.update(_configure_cuda(torch, opts.cuda_limit_percent))
            metadata.update(torch=str(torch.__version__), torch_threads=torch.get_num_threads())
        doc = root / "office.srt"
        doc.write_text(_subtitle(), encoding="utf8", newline="\n")
        owner = Principal("sample", frozenset({"office"}), True)
        who = Principal("sample", frozenset({"office"}), False, "client")
        start = time.perf_counter()
        with closing(KnowledgeBase(root / "catalog")) as kb:
            open_ms = _elapsed(start)
            start = time.perf_counter()
            published = kb.ingest(owner, doc, "office")
            index_ms = _elapsed(start)
            if published["segments"] != len(_CUES):
                raise RuntimeError("Subtitle parsing changed")
            print(f"Opened in {open_ms} ms, indexed in {index_ms} ms", flush=True)
            probe = _Search(kb, who, opts)
            trials = {}
            serial = {}
            phases = [
                ("first", [_FIRST], 1),
                ("new", _FRESH, 1),
                ("repeat", [_FRESH[0]] * opts.repeats, 1),
                ("same", [_BURST] * 4, 4),
                ("parallel", _FRESH, 4),
            ]
            for name, panel, workers in phases:
                if name == "parallel":
                    # Use a fresh instance of the query cache while keeping the model and index warm.
                    from omnimind.query_cache import QueryCache

                    kb._retriever.query_cache = QueryCache(kb.encoder)
                stats = trials[name] = probe.measure(panel, workers)
                if name == "new":
                    serial = probe.vectors.copy()
                if name == "parallel":
                    stats["numerics"] = _agreement(
                        serial, probe.vectors, trials["new"]["rankings"], stats["rankings"]
                    )
                print(
                    f"{name}: {stats['model_calls']} model calls, P95 {stats['p95_ms']} ms",
                    flush=True,
                )
            if opts.cache_mb and (
                trials["same"]["encoded_rows"] != 1 or trials["repeat"]["model_calls"] != 0
            ):
                raise RuntimeError("Failed cache-sharing check")
            if not all(
                order == trials["new"]["rankings"][0] for order in trials["repeat"]["rankings"]
            ):
                raise RuntimeError("Repeated query changed ranking")
            if opts.batch_ms and trials["parallel"]["max_batch"] < 2:
                raise RuntimeError("No concurrent queries were batched")
            report = dict(
                protocol=_PROTOCOL,
                panel_sha256=_digest([_CUES, _FIRST, _BURST]),
                version=__version__,
                encoder=kb.encoder.name,
                device=opts.device,
                platform=platform.system(),
                python=platform.python_version(),
                numpy=np.__version__,
                mode=opts.mode,
                cuda_limit_percent=opts.cuda_limit_percent,
                cache_mb=opts.cache_mb,
                batch_ms=opts.batch_ms,
                open_ms=open_ms,
                index_ms=index_ms,
                trials=trials,
                resources=_resources(torch, cuda),
                **_residency(opts, kb.encoder),
                **metadata,
            )
            return _memory_fields(report)


def _memory_fields(report):
    # Original v1 reports predate host caching and have no recorded allocator limit.
    if ("host_layers" in report) != ("host_budget_mb" in report):
        raise ValueError("Incomplete host_layers and host_budget_mb")
    values = {"host_layers": 0, "host_budget_mb": 0, "cuda_limit_percent": None, **report}
    percent = values["cuda_limit_percent"]
    if percent is not None and (
        type(percent) is not int or not 1 <= percent <= 100 or values.get("device") != "cuda"
    ):
        raise ValueError("Invalid cuda_limit_percent")
    for field in _RESIDENCY:
        value = values.get(field)
        limit = 28 if field.endswith("_layers") else 65536
        if type(value) is not int or not 0 <= value <= limit:
            raise ValueError(f"Missing or invalid {field}")
    if values.get("encoder", "").startswith(("e5-omni:", "e5+gemma:")):
        from omnimind.e5 import _LAYER_BYTES

        if values["host_layers"] + values["resident_layers"] > 28:
            raise ValueError("Too many combined resident_layers and host_layers")
        if values["host_layers"] * _LAYER_BYTES > values["host_budget_mb"] * 1024**2:
            raise ValueError("host_layers exceed host_budget_mb")
    elif any(values[k] for k in _RESIDENCY):
        raise ValueError("Decoder residency data requires an E5 encoder")
    return values


def compare(left, right, *, compare_residency=False):
    if left.get("protocol") != _PROTOCOL:
        raise ValueError("Unexpected measurement protocol")
    left, right = _memory_fields(left), _memory_fields(right)
    # A fixed budget can select different layer counts as other processes use the GPU.
    fixed = ("cache_mb", "batch_ms") if compare_residency else _RESIDENCY
    for field in (
        "protocol",
        "panel_sha256",
        "version",
        "mode",
        "encoder",
        "device",
        "gpu",
        "gpu_device_bytes",
        "cuda_limit_percent",
        "torch",
        "torch_threads",
        "platform",
        "cuda",
        "numpy",
        "python",
        *fixed,
    ):
        if left.get(field) != right.get(field):
            raise ValueError(f"Unpaired {field}")
    e5 = left.get("encoder", "").startswith(("e5-omni:", "e5+gemma:"))
    if compare_residency and (not e5 or left.get("device") != "cuda"):
        raise ValueError("Decoder residency comparisons require E5 CUDA reports")
    if left["trials"].keys() != right["trials"].keys():
        raise ValueError("Unpaired runs")
    pairs = {}
    for name, a in left["trials"].items():
        b = right["trials"][name]
        if (a["workers"], a["calls"]) != (b["workers"], b["calls"]):
            raise ValueError("Unpaired workload")
        pairs[name] = dict(
            calls=a["calls"],
            p95_ms=[a["p95_ms"], b["p95_ms"]],
            model_calls=[a["model_calls"], b["model_calls"]],
            identical_scores=a["scores_sha256"] == b["scores_sha256"],
            changed_rankings=sum(x != y for x, y in zip(a["rankings"], b["rankings"], strict=True)),
        )
        if compare_residency:
            for field in _RESIDENCY:
                pairs[name][field] = [left[field], right[field]]
    return pairs


def _write_report(path, report):
    """Make a complete report visible in one step, without replacing a concurrent writer."""
    path.parent.mkdir(parents=True, exist_ok=True)
    target = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf8", newline="\n", dir=path.parent, suffix=".tmp", delete=False
    )
    tmp = Path(target.name)
    try:
        with target:
            json.dump(report, target, indent=2, sort_keys=True, allow_nan=False)
            target.write("\n")
            target.flush()
            os.fsync(target.fileno())
        if os.name == "nt":
            tmp.rename(path)  # Windows rename refuses an existing destination.
        else:
            path.hardlink_to(tmp)  # POSIX rename would silently overwrite another run.
    finally:
        tmp.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", choices=("local", "gemma", "e5", "e5+gemma"), default="local")
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument(
        "--cuda-limit-percent",
        type=int,
        help="Set the CUDA process allocator limit to 1–100 percent (default: leave unchanged)",
    )
    parser.add_argument("--gemma", type=Path)
    parser.add_argument(
        "--gemma-dtype",
        choices=("bfloat16", "float32"),
        help="Gemma compute dtype (default bfloat16, use float32 for the default CPU math)",
    )
    parser.add_argument("--e5", type=Path)
    parser.add_argument("--resident", type=int, choices=range(29), default=0)
    parser.add_argument("--decoder-mb", type=int, default=0)
    parser.add_argument(
        "--host-mb", type=int, default=0, help="Host RAM for streamed E5 layers in MiB (0–65536)"
    )
    parser.add_argument("--cache-mb", type=int, choices=(0, 4), default=4)
    parser.add_argument("--batch-ms", type=int, choices=range(9), default=0)
    parser.add_argument("--mode", choices=("dense", "hybrid"), default="hybrid")
    parser.add_argument("--repeats", type=int, default=32)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--compare", nargs=2, type=Path)
    parser.add_argument(
        "--compare-residency",
        action="store_true",
        help="Vary E5 host and GPU residency with cache, batching and CUDA limit fixed",
    )
    opts = parser.parse_args(argv)
    if opts.compare:
        left, right = (json.loads(p.read_bytes()) for p in opts.compare)
        print(json.dumps(compare(left, right, compare_residency=opts.compare_residency), indent=2))
        return
    if opts.compare_residency:
        parser.error("--compare-residency requires --compare")
    if not 1 <= opts.repeats <= 256 or not opts.output or opts.output.exists():
        parser.error("Choose 1..256 repeats and a new --output file")
    _write_report(opts.output, run(opts))


if __name__ == "__main__":
    main()
