import hashlib
import json
from pathlib import Path

import pytest

from benchmarks import mteb_snapshot as snapshot
from benchmarks import public_support_references as refs


def test_metadata_and_text_agree_regardless_of_order():
    items = [
        {"_id": "x", "title": "a", "text": "bc"},
        {"_id": "y", "title": "ab", "text": "c"},
    ]
    fields = ["title", "text"]
    assert refs._match_rows(items, reversed(items), fields) == 2
    for broken in [
        items[1:],
        [items[1], items[1]],
        [dict(items[1], _id="x"), items[1]],
        [items[0], dict(items[1], text="C")],
    ]:
        with pytest.raises(ValueError):
            refs._match_rows(broken, items, fields)
        with pytest.raises(ValueError):
            refs._match_rows(items, broken, fields)


def test_judgments_must_be_unique_and_positive():
    row = {"query-id": "q", "corpus-id": "d", "score": "1"}
    assert refs._labels([row]) == {("q", "d", "1"): 1}
    for bad in [[row, row], [{**row, "score": "0"}]]:
        with pytest.raises(ValueError):
            refs._labels(bad)


def _fixture(score=0.5):
    return {
        "task_name": refs.TASK,
        "dataset_revision": refs.REVISION,
        "scores": {
            "test": [
                {
                    "main_score": score,
                    "ndcg_at_10": score,
                    "hf_subset": "default",
                    "languages": ["eng-Latn"],
                }
            ]
        },
    }


@pytest.mark.parametrize(
    ("field", "bad"),
    [("hf_subset", "en"), ("languages", ["fra-Latn"]), ("ndcg_at_10", 1.1), ("main_score", 0.4)],
)
def test_unexpected_protocol_fails_closed(field, bad):
    fixture = _fixture()
    fixture["scores"]["test"][0][field] = bad
    with pytest.raises(ValueError, match="test score"):
        refs.summarize([(refs.BASELINE, "test", fixture)])


def test_aggregate_counts_and_provenance():
    rows = [
        (refs.BASELINE, "first", _fixture()),
        (f"results/demo__name/v1/experiments/variant/{refs.TASK}.json", "second", _fixture(0.8)),
        ("other", "", {**_fixture(0.9), "dataset_revision": "None"}),
        ("old", "", {"test": {}, "dataset_revision": refs.REVISION}),
    ]
    with pytest.raises(ValueError, match="baseline"):
        refs.summarize(rows[1:])
    result = refs.summarize(rows)
    assert result == refs.summarize(reversed(rows))
    assert result["included"] == 2 and result["task_files"] == 4
    assert result["excluded"] == {"legacy_format": 1, "other_or_missing_revision": 1}
    assert result["experiment_files"] == 1
    assert result["bm25s"]["blob"] == "first"
    assert result["median_ndcg_at_10"] == 0.65
    assert result["highest_recorded"]["model"] == "demo/name"


def test_git_batch_requires_every_blob_and_its_bytes(monkeypatch):
    raw = json.dumps(_fixture()).encode()
    blob = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw, usedforsecurity=False).hexdigest()
    listing = f"100755 blob {blob}\t{refs.BASELINE}\0".encode()
    digest = hashlib.sha256(listing).hexdigest()
    batch = f"{blob} blob {len(raw)}\n".encode() + raw + b"\n"

    def read(repo, command, *args, payload=None):
        if command == "ls-tree":
            return listing
        assert command == "cat-file" and args == ("--batch",)
        assert payload == f"{blob}\n".encode()
        return _stream

    monkeypatch.setattr(snapshot, "git", read)
    args = Path("repo"), "rev", refs.TASK, digest
    _stream = batch
    assert list(snapshot.results(*args)) == [(refs.BASELINE, blob, _fixture())]
    for _stream in (batch[:-1], batch.replace(b"0.5", b"0.9"), batch + b"x", b""):
        with pytest.raises(ValueError):
            list(snapshot.results(*args))


def test_published_reference_counts_and_pins():
    report = json.loads(
        (Path(__file__).parents[1] / "benchmarks/results/tex/public-references.json").read_bytes()
    )
    assert report["manifest_sha256"] == refs.MANIFEST and report["commit"] == refs.COMMIT
    assert report["mteb_sha256"] == refs.FILES and report["beir_sha256"] == refs.beir.FILES
    assert report["matched"] == {"positive_pairs": 5154, "corpus": 68184, "queries": 2906}
    panel = report["references"]
    assert sum(panel["excluded"].values()) + panel["included"] == panel["task_files"] == 245
    assert panel["experiment_files"] == 2 and panel["distinct_model_paths"] == 201
    assert panel["bm25s"]["ndcg_at_10"] == 0.24397
    assert panel["highest_recorded"]["ndcg_at_10"] == 0.62953
