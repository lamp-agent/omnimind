"""The public page fusion experiment separates ranking, population checks and labels."""

import json

import numpy as np
import pytest

from benchmarks import vidore_fusion as vf
from benchmarks.vidore_gemma import seal


def fixture(tmp_path, monkeypatch):
    data = tmp_path / "hr"
    data.mkdir()
    lexical = data / "lex"
    lexical.mkdir()
    gemma = data / "dense"
    pages = [str(i) for i in range(14)]
    order = {"11": pages, "12": pages[1:]}
    parents = {p: str(int(p) // 3) for p in pages}
    monkeypatch.setattr(vf, "_load_pages", lambda data_dir: (parents, ["11", "12"]))
    meta = {
        "dataset": "vidore/vidore_v3_hr",
        "revision": vf.SPLITS["hr"]["revision"],
        "language": "english",
        "split": "test",
        "pages": 14,
        "queries": 2,
        "rankings_sha256": {},
    }
    for name in ("hybrid", "whole"):
        p = lexical / f"{name}-ranks.json"
        p.write_text(json.dumps(order))
        meta["rankings_sha256"][name] = vf._digest(p)
    (lexical / "manifest.json").write_text(json.dumps(meta))
    values = np.tile(np.linspace(0.1, 0.9, 14, dtype=np.float32), (2, 1))
    matrix = dict(
        corpus_id=np.arange(14),
        query_id=np.array([11, 12]),
        has_text=np.ones(14, dtype=bool),
        image=values,
        markdown=values,
        joint=values,
        equal=values,
    )
    seal(data, gemma, matrix, model={"encoder": vf.ENCODER})
    return data, lexical, gemma


def test_rank_uses_no_labels_and_seals_all_methods(tmp_path, monkeypatch):
    data, lex, dense = fixture(tmp_path, monkeypatch)
    out = tmp_path / "results"
    manifest = vf.rank(data, lex, dense, out)
    assert manifest["questions"] == 2 and manifest["protocol"]["primary"] == "fusion"
    saved = json.loads((out / "private.json").read_bytes())
    assert set(saved) == set(vf.METHODS)
    assert saved["equal"]["11"] == [str(i) for i in range(13, 3, -1)]
    assert saved["hybrid"]["12"] == [str(i) for i in range(1, 11)]
    assert saved["fusion"]["11"][0] == "0"
    (out / "private.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="checksum"):
        vf.score(data, out)


@pytest.mark.parametrize("name", ["whole", "hybrid", "matrix"])
def test_reject_stale_inputs(tmp_path, monkeypatch, name):
    data, lex, dense = fixture(tmp_path, monkeypatch)
    p = dense / "scores.npz" if name == "matrix" else lex / f"{name}-ranks.json"
    p.write_bytes(p.read_bytes() + b" ")
    with pytest.raises(ValueError, match="changed"):
        vf.rank(data, lex, dense, tmp_path / "out")


@pytest.mark.parametrize("row", [[0], ["1", "1"], ["3"], "1", ["1", "2"]])
def test_invalid_population_or_depth(row):
    with pytest.raises(ValueError):
        vf._validate({"a": row}, {"1": "book", "2": "book"}, ["a"], 1)


@pytest.mark.parametrize("issue", ["shape", "nonzero", "qid", "bounds", "integer", "model"])
def test_reject_malformed_cosine_inputs(tmp_path, monkeypatch, issue):
    data, lex, dense = fixture(tmp_path, monkeypatch)
    with np.load(dense / "scores.npz", allow_pickle=False) as item:
        z = dict(item)
    if issue == "shape":
        z["image"] = z["image"].T
    elif issue == "nonzero":
        z["has_text"][0] = False
    elif issue == "qid":
        z["query_id"] = z["query_id"].astype(str)
    elif issue == "bounds":
        z["joint"][0, 0] = 1.1
    elif issue == "integer":
        z["joint"] = z["joint"].astype(int)
    np.savez(dense / "scores.npz", **z)
    path = dense / "manifest.json"
    m = json.loads(path.read_bytes())
    m["scores_sha256"] = vf._digest(dense / "scores.npz")
    m["blank_markdown"] = int((~z["has_text"]).sum())
    if issue == "model":
        m["model"] = {}
    path.write_text(json.dumps(m))
    with pytest.raises(ValueError):
        vf.rank(data, lex, dense, tmp_path / "out")


def test_rank_manifest_rejects_replayed_revision(tmp_path, monkeypatch):
    data, lex, dense = fixture(tmp_path, monkeypatch)
    path = lex / "manifest.json"
    obj = json.loads(path.read_bytes())
    obj["revision"] = "stale"
    path.write_text(json.dumps(obj))
    with pytest.raises(ValueError, match="split"):
        vf.rank(data, lex, dense, tmp_path / "out")
