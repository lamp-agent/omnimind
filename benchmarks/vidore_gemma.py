"""Local ViDoRe v3 page retrieval with EmbeddingGemma 2. See docs/vidore-gemma.md."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import tempfile
from importlib.metadata import version
from pathlib import Path

import numpy as np

from benchmarks.vidore_data import SPLITS, load_inputs, verified_paths
from omnimind import __version__
from omnimind.core import KnowledgeBase
from omnimind.types import Segment

PROTOCOL = "vidore-v3-gemma-pages-en-v1"
LANGUAGES = ("english",)
MODES = ("image", "markdown", "equal", "joint")


def _images(data_dir):
    import pyarrow.parquet as pq

    for path in verified_paths(data_dir, "corpus"):
        with pq.ParquetFile(path) as archive:
            for batch in archive.iter_batches(
                batch_size=4, columns=["corpus_id", "image.bytes"], use_threads=False
            ):
                for row in batch.to_pylist():
                    yield row["corpus_id"], (row["image"] or {}).get("bytes")


def _encode(kb, pages, queries, images):
    """One call per page representation or query, independent of batch padding."""
    texts = {p["corpus_id"]: p["markdown"] or "" for p in pages}
    questions = {q["query_id"]: q["query"].strip() for q in queries}
    if not texts or len(texts) != len(pages) or not questions or len(questions) != len(queries):
        raise ValueError("Expected unique page and query identifiers")
    if any(not q or len(q) > 4096 for q in questions.values()):
        raise ValueError("Invalid query length")
    qids = sorted(questions)
    queries = np.stack(
        [kb.encode([Segment(text=questions[i], meta={"is_query": True})])[0] for i in qids]
    )
    ids = sorted(texts)
    index = {page: i for i, page in enumerate(ids)}
    image = np.empty((len(ids), queries.shape[1]), dtype=np.float32)
    markdown = np.zeros_like(image)
    joint = np.empty_like(image)
    has_text = np.array([bool(texts[i].strip()) for i in ids])
    for page, blob in images:
        if page not in index or not blob:
            raise ValueError("Unrecognized, repeated or missing page image")
        i = index.pop(page)
        image[i] = kb.encode([Segment(modality="image", image=blob)])[0]
        if has_text[i]:
            markdown[i] = kb.encode([Segment(text=texts[page])])[0]
            joint[i] = kb.encode([Segment(modality="pdf", image=blob, text=texts[page])])[0]
        else:
            joint[i] = image[i]
        if len(index) % 100 == 0:
            print(f"{len(ids) - len(index)} of {len(ids)} pages encoded", flush=True)
    if index:
        raise ValueError("Incomplete image stream")
    return _similarities(ids, qids, has_text, queries, image, markdown, joint)


def _similarities(ids, qids, has_text, queries, image, markdown, joint):
    """Match retrieval._score_block, retaining signed cosines for full-corpus fusion."""
    scores = {
        "corpus_id": np.asarray(ids),
        "query_id": np.asarray(qids),
        "has_text": np.asarray(has_text),
    }
    for mode, vectors in (("image", image), ("markdown", markdown), ("joint", joint)):
        scores[mode] = np.einsum("ij,kj->ik", vectors, queries, optimize=False).T
    scores["equal"] = 0.5 * (scores["image"] + scores["markdown"])
    return scores


def _rank(scores):
    ids, qids = scores["corpus_id"], scores["query_id"]
    mask = scores["has_text"]
    if mask.dtype != np.bool_ or mask.shape != ids.shape or mask.sum() < 10:
        raise ValueError("Expected at least ten pages with text")
    for keys in (ids, qids):
        if keys.ndim != 1 or not len(keys) or len(np.unique(keys)) != len(keys):
            raise ValueError("Invalid page or query identifiers")
    rankings, details = {}, {}
    for mode in MODES:
        matrix = scores[mode]
        if matrix.shape != (len(qids), len(ids)) or not np.isfinite(matrix).all():
            raise ValueError("Invalid cosine matrix")
        run = {}
        ties = 0
        for qid, row in zip(qids, matrix, strict=True):
            values = np.where(mask, row, -np.inf) if mode == "markdown" else row
            order = np.lexsort((ids, -values))
            if values[order[9]] <= 1e-5:
                raise ValueError("Fewer than ten results above the dense search threshold")
            if len(order) > 10 and values[order[9]] == values[order[10]]:
                ties += 1
            run[str(qid)] = ids[order[:10]].tolist()
        digest = hashlib.sha256(json.dumps(run, sort_keys=True).encode()).hexdigest()
        rankings[mode] = run
        details[mode] = {"sha256": digest, "boundary_ties": ties}
    return rankings, details


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def seal(data_dir, run_dir, scores, model):
    """Persist private matrices and identify all four rankings before loading labels."""
    rankings, details = _rank(scores)
    (run_dir / "rankings").mkdir(parents=True, exist_ok=True)
    for mode, ranking in rankings.items():
        path = run_dir / "rankings" / f"{mode}.json"
        path.write_text(json.dumps(ranking, sort_keys=True), encoding="utf-8")
    cache = run_dir / "scores.npz"
    np.savez(cache, **scores)
    _write(
        run_dir / "manifest.json",
        {
            "protocol": PROTOCOL,
            "domain": data_dir.name,
            "revision": SPLITS[data_dir.name]["revision"],
            "model": model,
            "scores_sha256": _digest(cache),
            "rankings": details,
            "blank_markdown": int((~scores["has_text"]).sum()),
        },
    )


def score(data_dir, run_dir):
    """Reconstruct and verify every ranking before the separate scorer reads qrels."""
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    cache = run_dir / "scores.npz"
    if (
        manifest["protocol"] != PROTOCOL
        or manifest["domain"] != data_dir.name
        or manifest["revision"] != SPLITS[data_dir.name]["revision"]
        or manifest["scores_sha256"] != _digest(cache)
    ):
        raise ValueError("Run does not match the protocol, split or stored scores")
    with np.load(cache, allow_pickle=False) as data:
        rankings, details = _rank(dict(data))
    if details != manifest["rankings"] or any(
        _digest(run_dir / "rankings" / f"{mode}.json") != details[mode]["sha256"] for mode in MODES
    ):
        raise ValueError("Ranking checksum mismatch")

    from benchmarks.vidore_score import evaluate

    results = {}
    for mode, run in rankings.items():
        report = evaluate(run, data_dir, LANGUAGES, require_complete=True)
        results[mode] = report["overall"]
    return {
        "protocol": PROTOCOL,
        "dataset": report["dataset"],
        "revision": report["revision"],
        "split": report["split"],
        "languages": list(LANGUAGES),
        "coverage": report["coverage"],
        "blank_markdown": manifest["blank_markdown"],
        "model": manifest["model"],
        "rankings": details,
        "metrics": results,
    }


def _model_info(kb):
    import torch

    device = os.environ.get("OMNIMIND_GEMMA_DEVICE", "cpu")
    return {
        "encoder": kb.encoder.name,
        "device": device,
        "gpu": torch.cuda.get_device_name(device) if device.startswith("cuda") else None,
        "python": platform.python_version(),
        "omnimind": __version__,
        "torch": torch.__version__,
        "transformers": version("transformers"),
        "pillow": version("pillow"),
        "pyarrow": version("pyarrow"),
        "numpy": np.__version__,
    }


def _run(data_dir, run_dir):
    os.environ.update(
        OMNIMIND_ENCODER="gemma",
        OMNIMIND_GEMMA_BATCH_SIZE="1",
        OMNIMIND_OCR="0",
        OMNIMIND_AUDIO_MODE="off",
        OMNIMIND_ASR_MODEL="",
        OMNIMIND_VLM_URL="",
        OMNIMIND_TRANSLATION_PATH="",
        HF_HUB_OFFLINE="1",
    )
    pages, queries = load_inputs(data_dir, LANGUAGES)
    with tempfile.TemporaryDirectory() as temp:
        kb = KnowledgeBase(Path(temp))
        scores = _encode(kb, pages, queries, _images(data_dir))
        seal(data_dir, run_dir, scores, _model_info(kb))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    stages = parser.add_subparsers(dest="stage", required=True)
    for stage in ("encode", "score"):
        sub = stages.add_parser(stage)
        sub.add_argument("data_dir", type=Path)
        sub.add_argument("run_dir", type=Path)
        if stage == "score":
            sub.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.stage == "encode":
        _run(args.data_dir, args.run_dir)
    else:
        _write(args.output, score(args.data_dir, args.run_dir))


if __name__ == "__main__":
    main()
