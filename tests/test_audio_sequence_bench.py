"""Offline sequence protocol checks using only generated metadata and PCM."""

from __future__ import annotations

import wave
from pathlib import Path

import pytest

from benchmarks import audio_sequence as bench


def _rank(doc="ab", first=(0.0, 5.0), then=(16.0, 21.0)):
    def hit(interval):
        return {"document_id": doc, "start": interval[0], "end": interval[1]}

    return {"first": hit(first), "then": hit(then)}


def test_order_and_grounded_coverage_are_separate():
    score = bench.score([_rank("ba"), _rank()], "ab", "ba")
    assert score["reversed@1"] == score["hit@5"] == 1
    assert score["grounded@1"] == score["hit@1"] == 0
    partial = bench.score([_rank(first=(1.0, 3.49))], "ab", "ba")
    assert partial["grounded@1"] == 0 and partial["hit@1"] == 1
    assert bench.score([_rank(then=(16.0, 18.5))], "ab", "ba")["grounded@1"] == 1
    assert bench.score([_rank("other")], "ab", "ba")["other@1"] == 1
    assert bench.score([], "ab", "ba")["empty"] == 1


def test_no_cross_file_overlapping_or_duplicate_evidence():
    cross = _rank()
    cross["then"]["document_id"] = "ba"
    for ranked in ([cross], [_rank(then=(4.0, 6.0))], [_rank(), _rank()]):
        with pytest.raises(ValueError, match="ordered evidence"):
            bench.score(ranked, "ab", "ba")


def test_order_blind_guess_fails_one_direction_of_every_pair():
    same_guess = [_rank()]
    forward = bench.score(same_guess, "ab", "ba")
    reverse = bench.score(same_guess, "ba", "ab")
    result = bench.summarize([[forward, reverse]] * 25)
    assert result["counts"]["hit@1"] == 25
    assert result["counts"]["reversed@1"] == 25
    assert result["both_directions_hit"] == 0
    assert result["both_directions_grounded"] == 0
    with pytest.raises(ValueError, match="both directions"):
        bench.summarize([[forward]])


def test_reversed_pcm_and_separation(tmp_path: Path):
    left = b"\x12\x00" * (5 * bench.RATE)
    right = b"\x34\x00" * (5 * bench.RATE)
    ab = bench._join(tmp_path, left, right)
    ba = bench._join(tmp_path, right, left)
    assert ab != ba
    for path, first, then in ((ab, left, right), (ba, right, left)):
        with wave.open(str(path), "rb") as reader:
            assert reader.getnframes() == bench.RATE * 21
            assert reader.readframes(bench.RATE * 5) == first
            assert not any(reader.readframes(bench.RATE * 11))
            assert reader.readframes(bench.RATE * 5) == then


def test_selection_ignores_metadata_order_and_other_folds(tmp_path: Path):
    meta = tmp_path / "meta"
    meta.mkdir()
    path = meta / "esc50.csv"
    rows = [
        f"1-{i * 10 + j}-A-{i}.wav,1,{label}\n"
        for i, (label, _, _) in enumerate(bench.SCENES)
        for j in range(8)
    ]
    header = "filename,fold,category\n"
    path.write_text(header + "".join(rows), encoding="utf-8")
    selected = bench.pairings(tmp_path)
    assert len(set(selected)) == 50
    path.write_text(header + "".join(reversed(rows)) + "ignored.wav,2,dog\n", encoding="utf-8")
    assert selected == bench.pairings(tmp_path)
    path.write_text(header + "".join(rows[1:]), encoding="utf-8")
    with pytest.raises(ValueError, match="eight fold-1"):
        bench.pairings(tmp_path)
