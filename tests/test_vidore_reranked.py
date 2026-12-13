"""The optional cross-encoder changes only the order of a controlled subset."""

import json

import pytest
from test_vidore_fusion import fixture

from benchmarks import vidore_reranked as ce


def inputs(tmp_path, monkeypatch, fault=None):
    data, lex, dense = fixture(tmp_path, monkeypatch)
    path = lex / "manifest.json"
    meta = json.loads(path.read_bytes())
    meta["reranker_sha256"] = ce.RERANKER if fault != "model" else {}
    order = json.loads((lex / "hybrid-ranks.json").read_bytes())
    after = {q: list(reversed(row)) for q, row in order.items()}
    if fault == "missing":
        after["11"].pop()
    if fault == "query":
        after.pop("12")
    if fault == "order":
        monkeypatch.setitem(ce.PROTOCOL, "reranked_window", 4)
    fp = lex / "ce-ranks.json"
    fp.write_text(json.dumps(after))
    meta["rankings_sha256"]["ce"] = ce.vf._digest(fp) if fault != "hash" else "bad"
    path.write_text(json.dumps(meta))
    return data, lex, dense, tmp_path / "seal.json"


def test_prelabel_comparison(tmp_path, monkeypatch):
    args = inputs(tmp_path, monkeypatch)
    baseline = tmp_path / "baseline"
    ce.vf.rank(*args[:3], baseline)
    original = ce.vf._read((baseline / "private.json").read_bytes())
    result = ce.rank(*args)
    report, runs = ce._run(*args[:3])
    assert result == report
    assert runs["original"] == original["fusion"]
    assert runs["original_no_support"] == original["rrf"]
    assert runs["ce"]["11"][0] == "13"
    assert set(report["rankings_sha256"]) == set(runs) and len(runs) == 11
    with pytest.raises(FileExistsError):
        ce.rank(*args)
    args[-1].write_bytes(b"{}")
    with pytest.raises(ValueError, match="seal"):
        ce.score(*args)


@pytest.mark.parametrize("fault", ["model", "missing", "query", "order", "hash"])
def test_invalid_precomputed_runs(tmp_path, monkeypatch, fault):
    args = inputs(tmp_path, monkeypatch, fault)
    with pytest.raises(ValueError):
        ce.rank(*args)
    assert not args[-1].exists()
