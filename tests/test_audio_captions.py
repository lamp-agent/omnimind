"""Test FSD50K filtering and scoring entirely with generated local examples."""

import hashlib
import json
import wave
from dataclasses import replace

import httpx
import numpy as np
import pytest

from benchmarks import audio_captions as bench
from benchmarks.compare import compare


def _row(author, text):
    return {"license": bench.CC0, "uploader": author, "description": text}


def _rows():
    return {
        "1": _row("x", "A little bird sings in the wind and starts chirping"),
        "2": _row("y", "The bell in the clock strikes exactly three times"),
    }


def test_select_unique_recordists_clean_descriptions_and_cc0_only():
    rows = _rows()
    rows.update(
        {
            "3": _row(" X ", "Another musician on the stage playing a concert piece"),
            "4": _row("z", "An orchestra tuning up at the start of the concert"),
            "5": _row("z2", "An ORCHESTRA tuning up, at the start of the concert!"),
            "6": _row("z3", "A tune by someone was heard in a hall https://example.com"),
            "7": _row("z4", "A bird in the air"),
            "8": {**_row("z5", "Another song plays in the club on a piano"), "license": "by-nc"},
        }
    )
    selection = bench._select(rows, 2)
    assert bench._select(dict(reversed(list(rows.items()))), 2) == selection
    assert "2" in selection and len(set(selection) & {"1", "3"}) == 1
    with pytest.raises(ValueError, match="Insufficient"):
        bench._select(rows, 3)
    with pytest.raises(ValueError, match="numeric"):
        bench._select({"../other": rows["1"]}, 1)


def test_mismatched_payload_does_not_replace_cache(tmp_path):
    def request(req):
        return httpx.Response(200, content=b"bad-data")

    with httpx.Client(transport=httpx.MockTransport(request)) as client:
        target = tmp_path / "staged.wav"
        for limit, checksum, error in [
            (4, "", "Oversized"),
            (20, "", "WAV"),
            (20, "bad", "checksum"),
        ]:
            with pytest.raises(ValueError, match=error):
                bench._get(client, "https://example.org/sample", target, limit, checksum)
            assert not list(tmp_path.iterdir())


def _fixture(root, monkeypatch):
    rows = _rows()
    selected = bench._select(rows, 2)
    metadata = root / bench.META
    metadata.write_text(json.dumps(rows), encoding="utf8")
    folder = root / "fsd-eval"
    folder.mkdir()
    h = hashlib.sha256()
    for uid in selected:
        path = folder / (bench._key("audio", uid) + ".wav")
        with wave.open(str(path), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", "uncompressed"))
            wave_data = np.sin(np.arange(16000) * (2 * np.pi * int(uid) * 300 / 16000))
            f.writeframes((wave_data * 20000).astype("<i2").tobytes())
        h.update(hashlib.sha256(path.read_bytes()).digest())
    monkeypatch.setattr(bench, "N", 2)
    monkeypatch.setattr(bench, "N_SEGMENTS", 2)
    monkeypatch.setattr(bench, "META_SHA", bench._digest(metadata))
    monkeypatch.setattr(bench, "IDS_SHA", hashlib.sha256("\n".join(selected).encode()).hexdigest())
    monkeypatch.setattr(bench, "AUDIO_SHA", h.hexdigest())
    monkeypatch.setenv("OMNIMIND_ANN", "exact")
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    monkeypatch.delenv("OMNIMIND_TRANSLATION_PATH", raising=False)
    return bench.prepare(root)


def test_no_network_without_flag_and_pinned_metadata_and_wavs(tmp_path, monkeypatch):
    monkeypatch.setattr(httpx, "Client", lambda **kw: pytest.fail("network"))
    with pytest.raises(FileNotFoundError):
        bench.prepare(tmp_path)
    pairs = _fixture(tmp_path, monkeypatch)
    pairs[0].path.write_bytes(b"bad")
    with pytest.raises(ValueError, match="audio"):
        bench.prepare(tmp_path)
    (tmp_path / bench.META).write_bytes(b"invalid")
    with pytest.raises(ValueError, match="metadata"):
        bench.prepare(tmp_path)


def test_audio_ranking_deduplicates_windows_before_scoring():
    keys = {x: x for x in ("target", "another")}
    hits = [{"document_id": "another"}] * 10 + [{"document_id": "target"}]
    scores = bench._rank(hits, keys, "target")
    assert scores["hit@1"] == 0
    assert scores["recall@5"] == scores["recall@k"] == 1
    assert scores["mrr@k"] == 0.5
    assert bench._rank([], keys, "target")["nonempty"] == 0
    with pytest.raises(KeyError):
        bench._rank(hits, {}, "target")


def test_index_rejects_unrelated_paths_and_changes(tmp_path, monkeypatch):
    pairs = _fixture(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="new benchmark"):
        bench.evaluate(pairs, tmp_path)
    index = tmp_path / "baseline"
    result = bench.evaluate(pairs, index)
    assert "trace" not in result
    with pytest.raises(ValueError, match="Unexpected recording"):
        bench.evaluate([replace(pairs[0], digest="incorrect"), pairs[1]], index)
    with pytest.raises(ValueError, match="distinct"):
        bench.evaluate(pairs[:1], index)


def test_catalog_reuse_paired_traces_and_no_descriptions_in_report(tmp_path, monkeypatch):
    from omnimind import clap

    class Probe:
        name = "probe"
        dimension = 2

        def encode(self, batch):
            out = []
            for segment in batch:
                if segment.audio is None:
                    assert segment.meta["is_query"]
                    first = "bird" in segment.text
                else:
                    assert not segment.text
                    first = np.argmax(abs(np.fft.rfft(segment.audio))) < 450
                out.append((1, 0) if first else (0, 1))
            return np.asarray(out, dtype=np.float32)

    pairs = _fixture(tmp_path, monkeypatch)
    index = tmp_path / "shared"
    baseline = bench.evaluate(pairs, index, trace=True)
    monkeypatch.setattr(clap, "ClapEncoder", Probe)
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "clap")
    report = bench.evaluate(pairs, index, trace=True)
    assert report["audio_encoder"] == "probe"
    assert report["index"]["previously_indexed"] == len(pairs)
    assert report["retrieval"]["clap"]["counts"]["hit@1"] == 2
    assert all(p.description not in json.dumps(report) for p in pairs)
    assert str(tmp_path) not in json.dumps(report)
    paired = compare(report, baseline, "clap", "off", samples=50)
    assert paired["n"] == 2
    assert paired == compare(report, baseline, "clap", "off", samples=50)
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "hybrid")
    hybrid = bench.evaluate(pairs, index, trace=True)
    assert hybrid["retrieval"]["hybrid"]["counts"]["hit@1"] == 2


def test_no_model_loading_during_preparation_or_overwriting_source(tmp_path, monkeypatch):
    pairs = _fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(bench, "KnowledgeBase", lambda *a, **kw: pytest.fail("model loaded"))
    bench.main(["--prepare-only", "--root", str(tmp_path)])
    for source in (tmp_path / bench.META, pairs[0].path):
        with pytest.raises(SystemExit):
            bench.main(["--prepare-only", "--root", str(tmp_path), "--output", str(source)])


def test_registered_id_sensitivity_preserves_gallery_and_requires_a_complete_trace(
    tmp_path, monkeypatch
):
    pairs = _fixture(tmp_path, monkeypatch)
    report = bench.evaluate(pairs, tmp_path / "trial", trace=True)
    source = tmp_path / "esc50.csv"
    source.write_bytes(b"src_file\n1\n1\nUnknown\n")
    monkeypatch.setattr(
        bench, "AUDIT_FILES", {source.name: ("https://example.org", bench._digest(source))}
    )
    blocked = bench._key("query", "1")
    monkeypatch.setattr(bench, "EXCLUSION_SHA", hashlib.sha256(blocked.encode()).hexdigest())
    summary = bench.sensitivity(report, tmp_path)
    subset = bench.sensitivity(report, tmp_path, trace=True)
    assert "trace" not in summary
    assert subset["queries"] == 1 and subset["documents"] == 2
    assert report["queries"] == 2 and report["documents"] == 2
    assert subset["sensitivity"]["source_overlaps"]["esc50.csv"]["unknown_ids"] == 1
    assert subset["trace"]["retrieval"]["off"][0]["id"] == bench._key("query", "2")
    with pytest.raises(ValueError, match="Incompatible fingerprint"):
        compare(report, subset, "off", "off")
    report["trace"]["retrieval"]["off"].pop()
    with pytest.raises(ValueError, match="query set"):
        bench.sensitivity(report, tmp_path)
    source.write_bytes(b"bad")
    with pytest.raises(ValueError, match="unverified"):
        bench.sensitivity(report, tmp_path)


@pytest.mark.parametrize("count", [256, 244])
def test_archived_research_measures_use_correct_counts_and_paired_populations(count):
    from pathlib import Path

    folder = Path(bench.__file__).parent / "results" / "audio-captions"

    def load(name):
        result = json.loads((folder / f"{name}-{count}.json").read_text(encoding="utf8"))
        assert "trace" not in result
        return result

    controls = {}
    identities = set()
    for name in ("hybrid", "clap", "gemma", "local"):
        report = load(name)
        assert report["protocol"] == bench.PROTOCOL
        assert report["sha256"] == bench.ARTIFACTS
        assert report["queries"] == count and report["documents"] == bench.N
        assert report["index"]["segments"] == bench.N_SEGMENTS
        if count == 244:
            assert report["sensitivity"]["excluded_sha256"] == bench.EXCLUSION_SHA
        else:
            assert report["fingerprint"] == bench.FINGERPRINT
        identities.add(report["fingerprint"])
        mode = report["audio_mode"]
        measures = report["retrieval"][mode]
        counts = measures["counts"]
        assert (
            counts["hit@1"]
            <= counts["recall@5"]
            <= counts["recall@k"]
            <= counts["nonempty"]
            <= count
        )
        for key, value in counts.items():
            assert measures["overall"][key] == round(value / count, 6)
        controls[name] = counts
    assert len(identities) == 1
    for name, result in load("paired").items():
        assert result["fingerprint"] in identities
        assert result["n"] == count and result["bootstrap_samples"] == 10000
        lhs, rhs = name.split("-minus-")
        disagreement = result["first_rank_disagreement"]
        only_a, only_b = disagreement["candidate_only"], disagreement["reference_only"]
        assert only_a + only_b + disagreement["ties"] == count
        assert only_a - only_b == controls[lhs]["hit@1"] - controls[rhs]["hit@1"]
        from scipy.stats import binomtest

        assert binomtest(only_a, only_a + only_b).pvalue == pytest.approx(
            disagreement["two_sided_exact_p"]
        )
        for key in ("hit@1", "recall@k"):
            expected = round((controls[lhs][key] - controls[rhs][key]) / count, 6)
            assert result["candidate_minus_reference"][key]["delta"] == expected
    history = load("history")
    assert history["fingerprint"] in identities
    assert history["queries"] == count
    for key in ("candidate_union", "exact_before_silence_fix"):
        assert history[key]["against_gemma"]["n"] == count
