"""Small local fixtures. No benchmark data, labels, model downloads or Git history required."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from benchmarks import cache_io


def test_ordered_trials_share_only_temporary_catalog(monkeypatch, tmp_path):
    inputs = {"a": "orchid", "b": "rose", "c": "orchid", "d": "", "e": "violet"}
    questions = {
        str(i): q for i, q in enumerate(("rose", "orchid", "rose", "violet", "rose", "extra"))
    }
    monkeypatch.setattr(cache_io.pages, "_inputs", lambda _: (inputs, questions))
    # Shallow CI checkouts can use a second copy of the local module for this plumbing test.
    local = Path(cache_io.retrieval.__file__).read_bytes()
    monkeypatch.setattr(cache_io, "_reference_source", lambda: local)
    live = tmp_path / "live"
    monkeypatch.setenv("OMNIMIND_HOME", str(live))
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", "unused")
    out = tmp_path / "comparison"
    report = cache_io.compare(tmp_path / "hr", out)
    assert report["english_queries"] == 5 and report["pages"] == len(inputs)
    assert not live.exists() and os.environ["OMNIMIND_HOME"] == str(live)
    assert list(out.iterdir()) == [out / "report.json"]
    assert report == json.loads((out / "report.json").read_bytes())
    assert "orchid" not in json.dumps(report)
    hashes = set()
    for order, expected in cache_io.ORDERS.items():
        rows = report["trials"][order]
        assert tuple((r["version"], r["budget_mib"]) for r in rows) == expected
        for row in rows:
            assert 0 <= row["cache_bytes"] <= row["budget_mib"] * 1024**2
            assert row["seconds"] >= 0
            for key in ("read_bytes", "write_bytes"):
                if os.name == "nt":
                    assert isinstance(row[key], int) and row[key] >= 0
                else:
                    assert row[key] is None
            hashes.add(row["rankings_sha256"])
    assert len(hashes) == 1
    assert len(bytes.fromhex(hashes.pop())) == 32


@pytest.mark.parametrize("child", ["", "new", "objects/deep"])
def test_existing_catalog_or_directory_is_refused_before_open(tmp_path, child):
    live = tmp_path / "live"
    live.mkdir()
    marker = live / "catalog.sqlite3"
    marker.write_bytes(b"untouched")
    with pytest.raises(FileExistsError, match="new output"):
        cache_io.compare(tmp_path / "hr", live / child)
    assert marker.read_bytes() == b"untouched"
    assert list(live.iterdir()) == [marker]


@pytest.mark.parametrize("code,expected", [(1, RuntimeError), (0, ValueError)])
def test_no_unverified_reference_source(monkeypatch, code, expected):
    response = SimpleNamespace(returncode=code, stdout=b"unexpected")
    monkeypatch.setattr(cache_io.subprocess, "run", lambda *a, **k: response)
    with pytest.raises(expected):
        cache_io._reference_source()
