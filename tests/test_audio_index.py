"""Feature contracts for the optional independent CLAP index."""

import hashlib
import json
import wave

import httpx
import numpy as np
import pytest
from typer.testing import CliRunner

from omnimind.audio_index import SoundIndex
from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.server import create_app
from omnimind.types import Principal, Segment
from omnimind.verify import verify

OWNER = Principal("home", frozenset({"*"}), True)
PUBLIC = Principal("home", frozenset({"open"}))
OTHER = Principal("another", frozenset({"open"}), True)


def _wav(path, frequency):
    samples = np.sin(np.arange(16000) * 2 * np.pi * frequency / 16000)
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes((12000 * samples).astype("<i2").tobytes())
    return path


class Acoustic:
    name = "mock-sound-v1"
    dimension = 2

    def __init__(self):
        self.prompts = []

    def encode(self, batch):
        out = []
        for item in batch:
            if item.audio is not None:
                assert not item.text
                if not item.audio.any():
                    out.append([0, 0])
                    continue
                high = int(np.argmax(np.abs(np.fft.rfft(item.audio)))) > 500
            else:
                self.prompts.append(item.text)
                high = item.text == "bird"
            out.append([0, 1] if high else [1, 0])
        return np.array(out, dtype=np.float32)


class General:
    name = "base"

    def encode(self, batch):
        return np.array([[1, 0] if s.text else [0.6, 0.8] for s in batch], dtype=np.float32)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    for key in ("TRANSLATION_PATH", "ACCESS_FILE", "CLAP_PATH", "RERANK_MODEL"):
        monkeypatch.delenv("OMNIMIND_" + key, raising=False)
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    monkeypatch.setattr("omnimind.clap.ClapEncoder", Acoustic)


def test_backfill_keeps_original_ids_separate_tenants_and_revisions(tmp_path, monkeypatch):
    root = tmp_path / "library"
    kb = KnowledgeBase(root, encoder=General())
    path = _wav(tmp_path / "audio.wav", 200)
    old = kb.ingest(OWNER, path, "open")
    historical = kb.segments(PUBLIC, old["id"])[0]
    kb.ingest(OWNER, path, "closed")
    kb.ingest(OTHER, path, "open")
    latest = kb.ingest(OWNER, _wav(path, 700), "open")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "hybrid")
    kb = KnowledgeBase(root, encoder=General())
    with pytest.raises(RuntimeError, match="audio-index"):
        kb.search(PUBLIC, "bird")
    with pytest.raises(PermissionError):
        kb.sound.fill(kb, PUBLIC)
    writer = Principal("home", frozenset({"open"}), True)
    with pytest.raises(PermissionError):
        kb.sound.fill(kb, writer, "closed")
    assert kb.sound.status(kb, writer)["pending"] == 1
    assert kb.sound.fill(kb, writer)["indexed"] == 1
    assert kb.sound.status(kb, writer)["pending"] == 0
    assert kb.sound.status(kb, OTHER)["pending"] == 1
    assert kb.sound.status(kb, PUBLIC)["audible"] == 1
    assert verify(root, PUBLIC)["audio_indexed"] == 1
    assert verify(root, OTHER)["audio_indexed"] == 0
    assert kb.sound.fill(kb, writer)["indexed"] == 0
    current = kb.search(PUBLIC, "bird", mode="dense")[0]
    assert current["document_id"] == latest["id"]
    assert current["score"] == pytest.approx(0.88)
    assert current["scores"]["audio"] == 1.0
    with pytest.raises(RuntimeError, match="audio-index"):
        kb.search(PUBLIC, "engine", as_of=old["created_at"])
    assert kb.sound.fill(kb, writer, history=True)["indexed"] == 1
    past = kb.search(PUBLIC, "engine", as_of=old["created_at"])[0]
    assert past["id"] == historical["id"] and not past["is_current"]
    assert kb.evidence(PUBLIC, historical["id"])["document_id"] == old["id"]
    with kb.connection() as db:
        assert db.execute("SELECT count(*) FROM audio_vectors").fetchone()[0] == 2
    kb.delete(writer, latest["id"])
    with kb.connection() as db:
        assert not db.execute("SELECT 1 FROM audio_vectors").fetchall()
    assert len(kb.documents(OTHER)) == 1


def test_english_translation_and_exclusions(tmp_path, monkeypatch):
    class Translator:
        def english(self, query):
            assert query == "鸟叫"
            return "bird"

    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "hybrid")
    monkeypatch.setenv("OMNIMIND_TRANSLATION_PATH", "fixture")
    monkeypatch.setattr("omnimind.translation.LocalTranslator", Translator)
    kb = KnowledgeBase(tmp_path / "lib", encoder=General())
    high = _wav(tmp_path / "sound.wav", 740)
    kb.ingest(OWNER, high, "open")
    kb.ingest(OWNER, _wav(tmp_path / "low.wav", 220), "open")
    path = tmp_path / "manual.txt"
    path.write_text("鸟叫", encoding="utf8")
    kb.ingest(OWNER, path, "open")
    probes = kb.sound.encoder.prompts
    assert kb.search(PUBLIC, "鸟叫", mode="lexical")[0]["source"] == "manual.txt"
    assert kb.search(PUBLIC, "鸟叫", modalities=["text"])[0]["source"] == "manual.txt"
    assert kb.search(PUBLIC, media=high)
    assert not probes
    assert kb.search(PUBLIC, "鸟叫", modalities=["audio"])[0]["source"] == "sound.wav"
    assert probes == ["bird"]
    assert kb.search(PUBLIC, "engine", modalities=["audio"])[0]["source"] == "low.wav"
    assert probes == ["bird", "engine"]
    assert kb.search(OTHER, "bird") == [] and len(probes) == 2


def test_ingest_failure_is_atomic_and_silence_has_no_fake_text(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "clap")
    kb = KnowledgeBase(tmp_path / "lib", encoder=General())
    path = _wav(tmp_path / "a.wav", 0)
    old = kb.ingest(OWNER, path, "open")
    assert kb.search(PUBLIC, "engine") == []
    assert kb.sound.fill(kb, OWNER)["indexed"] == 0
    assert kb.sound.encode([Segment(modality="video", text="bird")]) == [None]
    kb.sound.encoder.encode = lambda _: np.full((1, 2), np.nan)
    with pytest.raises(RuntimeError, match="Invalid audio"):
        kb.ingest(OWNER, _wav(path, 520), "open")
    assert kb.documents(PUBLIC)[0]["id"] == old["id"]
    with kb.connection() as db:
        assert db.execute("SELECT count(*),count(vec) FROM audio_vectors").fetchone()[:] == (1, 0)


def test_digital_silence_is_not_an_acoustic_candidate_but_video_keeps_visual_score(
    tmp_path, monkeypatch
):
    from omnimind import media

    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "hybrid")
    kb = KnowledgeBase(tmp_path / "lib", encoder=General())
    kb.ingest(OWNER, _wav(tmp_path / "silence.wav", 0), "open")
    assert kb.search(PUBLIC, "engine", mode="dense") == []
    assert kb.search(PUBLIC, "engine") == []
    assert kb.sound.encoder.prompts == []
    # A name remains searchable as metadata. Digital silence has no sound score.
    assert kb.search(PUBLIC, "silence", mode="lexical")[0]["source"] == "silence.wav"
    path = tmp_path / "silent-video.mp4"
    path.write_bytes(b"fixture")

    def silent_video(_):
        yield Segment(modality="video", start=0, end=1)

    monkeypatch.setattr(media, "extract", silent_video)
    kb.ingest(OWNER, path, "open")
    hits = kb.search(PUBLIC, "engine", mode="dense")
    assert [h["modality"] for h in hits] == ["video"]
    assert "audio" not in hits[0]["scores"]


def test_backfill_deleted_source_cannot_reappear(tmp_path, monkeypatch):
    kb = KnowledgeBase(tmp_path / "lib", encoder=General())
    record = kb.ingest(OWNER, _wav(tmp_path / "a.wav", 420), "open")
    encoder = Acoustic()
    fn = encoder.encode

    def concurrent_delete(rows):
        kb.delete(OWNER, record["id"])
        return fn(rows)

    monkeypatch.setattr(encoder, "encode", concurrent_delete)
    report = SoundIndex(encoder=encoder, mode="clap").fill(kb, OWNER)
    assert report["concurrent_changes"] == 1 and report["indexed"] == 0
    assert not kb.documents(OWNER)


def test_cli_resumes_without_main_encoder(tmp_path, monkeypatch):
    root = tmp_path / "lib"
    kb = KnowledgeBase(root, encoder=General())
    kb.ingest(OWNER, _wav(tmp_path / "a.wav", 650), "open")
    monkeypatch.setenv("OMNIMIND_HOME", str(root))
    monkeypatch.setenv("OMNIMIND_TENANT", OWNER.tenant)
    monkeypatch.setenv("OMNIMIND_ENCODER", "unavailable")
    for count in [1, 0]:
        result = CliRunner().invoke(app, ["audio-index", "-c", "open"])
        assert result.exit_code == 0
        assert json.loads(result.stdout)["indexed"] == count


def test_expert_shortlist_receives_native_scores(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "hybrid")
    kb = KnowledgeBase(tmp_path / "lib", encoder=General())
    kb.ingest(OWNER, _wav(tmp_path / "a.wav", 1000), "open")
    kb.ingest(OWNER, _wav(tmp_path / "b.wav", 300), "open")

    # Even if the native index misses all candidates the expert can recover one.
    def missed(*_, signed=False, ann="exact"):
        assert not signed  # The audio expert merges positive scores only.
        return {}

    monkeypatch.setattr(kb._retriever, "_dense", missed)
    hit = kb.search(PUBLIC, "bird", mode="dense")[0]
    assert hit["source"] == "a.wav" and hit["score"] == pytest.approx(0.88)
    with kb.connection(write=True) as db:
        db.execute("UPDATE audio_vectors SET encoder='another-version'")
    with pytest.raises(RuntimeError, match="incomplete"):
        kb.search(PUBLIC, "bird", mode="dense")
    assert kb.sound.fill(kb, OWNER)["indexed"] == 2
    with kb.connection(write=True) as db:
        db.execute("UPDATE audio_vectors SET vec=zeroblob(length(vec))")
    assert verify(kb.root, PUBLIC)["issues"] == {"audio_vector_norm": 2}


@pytest.mark.asyncio
async def test_scoped_sound_status_for_pre_upgrade_catalog(tmp_path, monkeypatch):
    root = tmp_path / "kb"
    kb = KnowledgeBase(root, encoder=General())
    sound = _wav(tmp_path / "bird.wav", 690)
    source = kb.ingest(OWNER, sound, "open")
    kb.ingest(OWNER, sound, "private")
    kb.ingest(OTHER, sound, "open")
    eid = kb.segments(PUBLIC, source["id"])[0]["id"]
    with kb.connection(write=True) as db:
        db.execute("DROP TABLE audio_vectors")
    assert verify(root, PUBLIC)["ok"]
    grants = tmp_path / "access.json"
    record = dict(
        tenant="home",
        subject="unit",
        collections=["open"],
        write=False,
        sha256=hashlib.sha256(b"read").hexdigest(),
    )
    grants.write_text(json.dumps({"tokens": [record]}))
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(grants))
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "hybrid")
    kb = KnowledgeBase(root, encoder=General())
    transport = httpx.ASGITransport(app=create_app(kb), client=("127.0.0.1", 41))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        assert (await client.get("/api/status")).status_code == 401
        client.headers["authorization"] = "Bearer read"

        def info(ready):
            return dict(
                mode="hybrid",
                translation=False,
                total=1,
                indexed=ready,
                audible=ready,
                pending=1 - ready,
            )

        assert (await client.get("/api/status")).json()["sound_index"] == info(0)
        params = dict(query="bird", modalities=["audio"])
        assert (await client.post("/api/search", json=params)).status_code == 503
        assert kb.sound.fill(kb, OWNER, "open")["indexed"] == 1
        assert (await client.get("/api/status")).json()["sound_index"] == info(1)
        hit = (await client.post("/api/search", json=params)).raise_for_status().json()[0]
        assert hit["id"] == eid and hit["scores"]["audio"] == 1
    assert verify(root, PUBLIC)["ok"]
    with kb.connection(write=True) as db:
        db.execute("UPDATE audio_vectors SET encoder='clap-htsat-unfused:512:v1:float32:demo'")
    assert verify(root, PUBLIC)["issues"] == {"audio_dimension": 1}
    assert verify(root, OTHER)["ok"]
