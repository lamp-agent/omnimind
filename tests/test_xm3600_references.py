"""Test the offline public reference extractor without model or dataset access."""

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from benchmarks import xm3600_references as refs


def _fixture(score=0.75):
    return {
        "task_name": refs.TASK,
        "dataset_revision": refs.REVISION,
        "mteb_version": "2.13.1",
        "scores": {
            "test": [
                {"hf_subset": "en", "ndcg_at_10": 1.0},
                {
                    "hf_subset": "zh",
                    "languages": ["zho-Hans"],
                    "main_score": score,
                    "ndcg_at_10": score,
                    "recall_at_1": 0.2,
                    "recall_at_5": 0.8,
                    "recall_at_10": 0.9,
                    "private_field": "ignored",
                },
            ],
            "validation": [{"hf_subset": "zh", "ndcg_at_10": 1.0}],
        },
    }


@pytest.mark.skipif(not shutil.which("git"), reason="Git needed for the offline replay")
def test_replay_reads_only_pinned_objects(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "public results"
    repo.mkdir()
    refs._git(repo, "init", "--quiet", "--template=")
    task_file = f"{refs.TASK}.json"
    for name, score in [("org__test", 0.7), ("dnotitia__DNA-VL-STEER-2B", 0.8), ("org__old", 1)]:
        path = repo / "results" / name / ("f" * 40) / task_file
        path.parent.mkdir(parents=True)
        data = _fixture(score)
        if name == "org__old":
            data["dataset_revision"] = "0" * 40
        path.write_bytes(json.dumps(data).encode())
    (repo / "private.txt").write_bytes(b"ignored")
    refs._git(repo, "add", "--", "results", "private.txt")
    tree = refs._git(repo, "write-tree").decode().strip()
    listing = refs._git(repo, "ls-tree", "-r", "-z", tree)
    selected = sorted(line + b"\0" for line in listing.split(b"\0") if line.endswith(b".json"))
    digest = hashlib.sha256(b"".join(selected)).hexdigest()
    monkeypatch.setattr(refs, "COMMIT", tree)
    monkeypatch.setattr(refs, "MANIFEST_SHA256", digest)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "wrong-repo"))
    for path in repo.rglob(task_file):
        path.write_bytes(b"worktree changed")
    args = ["--repo", str(repo)]
    refs.main(args)
    text = capsys.readouterr().out
    assert str(tmp_path) not in text and "ignored" not in text and "org/old" not in text
    report = json.loads(text)
    assert report["counts"] == {
        "task_files": 3,
        "included": 2,
        "excluded": 1,
        "excluded_by_dataset_revision": {"0" * 40: 1},
    }
    first, second = report["results"]
    assert [first["ndcg_at_10"], second["ndcg_at_10"]] == [0.8, 0.7]
    assert first["model"] == "dnotitia/DNA-VL-STEER-2B"
    assert "calibration" in first and "calibration" not in second
    assert second["url"].endswith(f"/{tree}/results/org__test/{'f' * 40}/{task_file}")
    output = tmp_path / "aggregate.json"
    refs.main([*args, "--output", str(output)])
    assert output.read_bytes() == text.encode()
    with pytest.raises(ValueError, match="manifest"):
        refs._manifest(b"".join(selected[1:]))
    with pytest.raises(ValueError, match="manifest"):
        refs._manifest(listing.replace(b"org__test", b"org__edit"))
    with pytest.raises(ValueError, match="manifest"):
        refs._manifest(listing + selected[0])
    with pytest.raises(ValueError, match="manifest"):
        refs._manifest(listing[:-1])


def test_reject_changed_git_blob():
    raw = json.dumps(_fixture()).encode()
    oid = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw, usedforsecurity=False).hexdigest()
    assert refs._read_result(oid, raw)["task_name"] == refs.TASK
    with pytest.raises(ValueError, match="checksum"):
        refs._read_result(oid, raw.replace(b"0.75", b"0.85"))


@pytest.mark.parametrize("issue", ["missing", "duplicate", "wrong-script", "wrong-main"])
def test_require_exact_zh_subset(issue):
    data = _fixture()
    test = data["scores"]["test"]
    if issue == "missing":
        test.pop()
    elif issue == "duplicate":
        test.append(test[-1])
    elif issue == "wrong-script":
        test[-1]["languages"] = ["zho-Hant"]
    else:
        test[-1]["main_score"] = 0.1
    with pytest.raises(ValueError, match="test/zh|main score"):
        refs._reference("results/org__test/rev/file", "blob", data)


@pytest.mark.parametrize("bad", [None, "0.1", True, -0.1, 1.2, float("nan"), float("inf")])
def test_require_valid_metrics(bad):
    data = _fixture()
    data["scores"]["test"][-1]["recall_at_10"] = bad
    with pytest.raises(ValueError, match="metrics"):
        refs._reference("results/org__test/rev/file", "blob", data)


def test_no_partial_report_or_local_paths_on_missing_repo(tmp_path, capsys):
    out = tmp_path / "report.json"
    with pytest.raises(SystemExit):
        refs.main(["--repo", str(tmp_path / "missing"), "--output", str(out)])
    captured = capsys.readouterr()
    assert not out.exists() and not captured.out
    assert "offline" in captured.err and str(tmp_path) not in captured.err


def test_no_local_paths_on_write_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(refs, "summarize", lambda _repo: {})
    with pytest.raises(SystemExit):
        refs.main(["--repo", str(tmp_path), "--output", str(tmp_path)])
    err = capsys.readouterr().err
    assert "write" in err and str(tmp_path) not in err


def test_published_snapshot():
    path = Path(__file__).parents[1] / "benchmarks/results/xm3600-zh-references.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    assert report["source"]["commit"] == refs.COMMIT
    assert report["source"]["manifest_sha256"] == refs.MANIFEST_SHA256
    assert report["protocol"]["revision"] == refs.REVISION
    counts = report["counts"]
    assert (counts["task_files"], counts["included"], counts["excluded"]) == (53, 12, 41)
    assert sum(counts["excluded_by_dataset_revision"].values()) == counts["excluded"]
    rows = report["results"]
    assert len({r["model"] for r in rows}) == len(rows) == counts["included"]
    assert [r["model"] for r in rows if "calibration" in r] == ["dnotitia/DNA-VL-STEER-2B"]
    assert rows[0]["model"] == "Haon-Chen/e5-omni-7B"
    assert rows[0]["ndcg_at_10"] == max(r["ndcg_at_10"] for r in rows) == 0.86535
