"""Temporal retrieval protocol tests use only small synthetic examples."""

import hashlib
import json

import pytest

from benchmarks import moment
from benchmarks.moment import Query, Span, _iou, _report, _score, _select, _summary


def request(gold=True):
    return Query(
        "does not enter report",
        "aerospace",
        "public",
        1 if gold else 3,
        (Span("video", 2.0, 6.0),) if gold else (),
    )


def test_iou_requires_same_source_and_overlap():
    target = Span("x", 1, 5)
    assert _iou(target, Span("other", 1, 5)) == 0
    assert _iou(target, Span("x", 5, 9)) == 0
    assert _iou(target, Span("x", 3, 7)) == pytest.approx(1 / 3)
    assert _iou(target, Span("x", 1, 3)) == 0.5
    assert _iou(target, target) == 1


@pytest.mark.parametrize(
    "start,end", [(-1, 2), (1, 1), (2, 1), (0, float("inf")), (float("nan"), 2)]
)
def test_reject_malformed_interval(start, end):
    with pytest.raises(ValueError):
        Span("x", start, end)


def test_ranked_temporal_hit_and_top_five_cutoff():
    q = request()
    fail = Span("wrong", 2, 6)
    boundary = Span("video", 2, 4)
    assert _score(q, [boundary]).first == 0.5
    assert _summary([_score(q, [boundary])])["recall@1"] == 1
    ranked = [fail] * 4 + [boundary, q.gold[0]]
    result = _score(q, ranked)
    assert (result.first, result.best, result.video_hit) == (0, 0.5, True)
    assert _score(q, [fail] * 5 + [boundary]).best == 0


def test_no_answer_requires_explicit_empty_prediction():
    q = request(False)
    rows = [_score(q, []), _score(q, None), _score(q, [Span("x", 1, 2)])]
    stats = _summary(rows)
    assert stats["failures"] == 1 and stats["empty"] == 1
    assert stats["n"] == 3 and stats["hit1"] == stats["hit5"] == 1
    assert stats["mean_best_tiou@5"] == pytest.approx(1 / 3, abs=1e-6)
    assert _score(request(), []).best == 0


def test_diagnostic_window_ceiling_never_changes_prediction_score():
    q = request()
    trials = [_score(q, [Span("video", 0, 1)]), _score(request(False), [])]
    hit = _report(trials, {"video": [Span("video", 2, 4)]})
    miss = _report(trials, {"video": [Span("video", 0, 1)]})
    assert hit["positive"] == miss["positive"]
    assert hit["positive"]["hit5"] == 0
    assert hit["positive"]["asset_ci95"] == [0.0, 0.0]
    assert hit["all"]["hit1"] == 1
    assert hit["tier"]["3"]["recall@1"] == 1
    assert hit["diagnostics"]["positive_right_video_in_first5"] == 1
    assert hit["diagnostics"]["positive_reachable_with_one_window"] == 1
    assert miss["diagnostics"]["positive_reachable_with_one_window"] == 0
    assert q.text not in json.dumps(hit)


def test_paired_delta_keeps_positive_queries_together_by_source():
    from dataclasses import replace

    first = request()
    second = replace(first, text="other")
    third = replace(first, split="rolling", gold=(Span("another", 1, 2),))
    no_answer = request(False)
    better = [_score(q, list(q.gold)) for q in (first, second)]
    worse = [_score(q, []) for q in (first, second)]
    current = [*better, _score(third, []), _score(no_answer, [])]
    raw = [*worse, _score(third, list(third.gold)), _score(no_answer, None)]
    full = moment._paired(current, raw)
    assert full["asset_clusters"] == 2 and full["n"] == 3
    assert full["recall@5"] == {
        "gained": 2,
        "lost": 1,
        "delta": 0.333333,
        "asset_ci95": [-1.0, 1.0],
    }
    public = moment._paired(current, raw, "public")
    assert public["n"] == 2 and public["asset_clusters"] == 1
    assert public["recall@1"]["asset_ci95"] == [1.0, 1.0]
    assert moment._paired(current, raw, "rolling")["recall@1"]["delta"] == -1.0
    assert moment._paired(better, worse, "rolling") == {"n": 0}
    with pytest.raises(ValueError, match="Unpaired"):
        moment._paired(current, raw[::-1])
    with pytest.raises(ValueError):
        moment._paired(current, raw[:-1])


def test_paired_requires_moments_and_scoring():
    for flags in ([], ["--mode", "dense"], ["--moments", "--prepare-only"]):
        with pytest.raises(SystemExit):
            moment.main(["--paired", *flags])


def test_cli_split_filters_requests_without_filtering_gallery(tmp_path, monkeypatch):
    from dataclasses import replace

    public = request()
    queries = [public, replace(public, split="rolling")]
    videos = [{"duration_s": 3}, {"duration_s": 4}]
    monkeypatch.setattr(moment, "prepare", lambda *_: (videos, queries))

    def run(root, index, gallery, selected, mode, *, paired):
        assert selected == [public] and gallery == videos
        assert mode == "moments" and paired
        return {}

    monkeypatch.setattr(moment, "evaluate", run)
    monkeypatch.setattr(moment.os, "environ", moment.os.environ.copy())
    output = tmp_path / "public.json"
    args = [
        "--root",
        str(tmp_path),
        "--split",
        "public",
        "--moments",
        "--paired",
        "--output",
        str(output),
    ]
    moment.main(args)
    stats = json.loads(output.read_bytes())
    assert stats["queries"] == 1 and stats["documents"] == 2
    assert stats["split"] == "public" and len(stats["moments_sha256"]) == 64
    assert public.text not in output.read_text()
    with pytest.raises(SystemExit):
        moment.main(args)


def test_excluded_targets_are_never_relabelled_as_negatives():
    def asset(key):
        return dict(
            asset_id=key,
            vertical="robotics",
            license="public_domain",
            license_status="confirmed",
            duration_s=10,
            file={"sha256": key},
        )

    def row(key, source):
        return dict(
            query_id=key,
            text="caption",
            vertical="robotics",
            tier=1 if source else 3,
            split="public",
            gold_moments=[dict(asset_id=source, t_in=1, t_out=3)] if source else [],
        )

    excluded = next(iter(moment.EXCLUDE))
    assets = [asset(excluded), asset("wanted")]
    questions = [row("kept", "wanted"), row("missing", excluded), row("negative", None)]
    gallery, queries = _select(assets, questions)
    assert gallery == [asset("wanted")]
    assert len(queries) == 2 and queries[0].gold and not queries[1].gold
    with pytest.raises(ValueError, match="duplicate"):
        _select(assets, questions + [questions[0]])
    with pytest.raises(ValueError, match="outside"):
        _select(assets, [row("oops", "unknown")])
    with pytest.raises(ValueError, match="license"):
        _select([{**assets[1], "license_status": "pending"}], questions)


def test_asset_download_is_explicit_and_hash_checked(tmp_path, monkeypatch):
    content = b"abcdef"
    sha = hashlib.sha256(content).hexdigest()
    path = tmp_path / "videos" / "fixture.mp4"
    seen = []

    def fetch(url, start, stop, size):
        seen.append((url, start, stop, size))
        return content[start : stop + 1]

    monkeypatch.setattr(moment, "_range", fetch)
    args = (path, "videos/fixture.mp4", len(content), sha)
    with pytest.raises(ValueError, match="Expected"):
        moment._asset(*args, False)
    assert not seen
    moment._asset(*args, True)
    moment._asset(*args, True)
    assert len(seen) == 1
    path.write_bytes(b"badbad")
    with pytest.raises(ValueError, match="mismatch"):
        moment._asset(*args, True)
    assert path.read_bytes() == b"badbad"


def test_no_unverified_partial_media_on_disk(tmp_path, monkeypatch):
    path = tmp_path / "sample.mp4"
    monkeypatch.setattr(moment, "_range", lambda *args: b"x")
    with pytest.raises(ValueError, match="mismatch"):
        moment._asset(path, "videos/sample.mp4", 1, "0" * 64, True)
    assert not list(tmp_path.iterdir())


def test_unknown_index_rejected_before_open(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    for setting in ("ASR_MODEL", "VLM_MODEL", "VLM_URL", "OCR"):
        monkeypatch.delenv("OMNIMIND_" + setting, raising=False)
    (tmp_path / "unrelated").write_text("operator data", encoding="utf8")
    with pytest.raises(ValueError, match="benchmark-only cache"):
        moment._open_index(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["unrelated"]


@pytest.mark.parametrize(
    ("retrieval", "paired"), [("dense", False), ("moments", False), ("moments", True)]
)
def test_no_gold_or_titles_reach_search_or_report(tmp_path, monkeypatch, retrieval, paired):
    from contextlib import contextmanager
    from types import SimpleNamespace

    queries = [request(), request(False)]
    log = []
    asset_id = "video"
    digest = "b" * 64
    videos = [{"asset_id": asset_id, "file": {"sha256": digest, "name": "descriptive.mp4"}}]

    class Catalog:
        encoder = SimpleNamespace(name="synthetic")
        enricher = SimpleNamespace(name="off")

        def documents(self, principal, collection):
            return []

        def ingest(self, principal, path, collection, *, title, source):
            assert title == "item" and source == digest
            return {"title": title, "sha256": source, "id": "id1", "segments": 1}

        def search(self, principal, text, *, collection, limit, mode):
            assert retrieval == "dense" or paired
            assert text == queries[0].text and collection == "moments"
            assert limit == 5 and mode == "dense"
            log.append("searched")
            if paired:
                return []
            return [{"document_id": "id1", "start": 2, "end": 6}]

        def moments(self, principal, text, *, collection, limit):
            assert retrieval == "moments"
            assert text == queries[0].text and collection == "moments" and limit == 5
            log.append("searched")
            return [{"document_id": "id1", "start": 2, "end": 6, "segments": []}]

        @contextmanager
        def connection(self):
            assert log == ["searched"] * (4 if paired else 2)
            yield SimpleNamespace(execute=lambda *_: [(2, 6)])

        def close(self):
            log.append("closed")

    monkeypatch.setattr(moment, "_open_index", lambda _: Catalog())
    result = moment.evaluate(
        tmp_path, tmp_path / "index", videos, queries, retrieval, paired=paired
    )
    assert result["scores"]["all"]["hit1"] == 1
    assert result["scores"]["tier"]["3"]["hit1"] == 0
    if paired:
        assert result["paired_dense"]["positive"]["recall@1"]["gained"] == 1
        assert result["paired_dense"]["scores"]["tier"]["3"]["hit1"] == 1
    else:
        assert "paired_dense" not in result
    assert log[-1] == "closed"
    encoded = json.dumps(result)
    for private in (queries[0].text, "descriptive.mp4", "id1", digest, str(tmp_path)):
        assert private not in encoded
