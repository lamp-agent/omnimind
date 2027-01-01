"""Real, generated media fixtures. No network, models or system FFmpeg required."""

from __future__ import annotations

import json
import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from fractions import Fraction
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import av
import numpy as np
import pytest
from PIL import Image

from omnimind.core import KnowledgeBase
from omnimind.media import (
    SUPPORTED_EXTENSIONS,
    Limits,
    MediaError,
    audio_clip,
    extract,
    modality_for,
)
from omnimind.moment_quotes import MomentQuoteRequest, locate_quotes
from omnimind.types import Principal


def test_unicode_offsets_cover_entire_source(tmp_path):
    path = tmp_path / "文档.MD"
    body = "段落。\r\n" * 235 + "序" * 1420 + "The final token."
    path.write_bytes(body.encode("utf-8-sig"))
    segments = list(extract(path))
    assert len(segments) >= 3
    assert segments[-1].text.endswith("The final token.")
    seen = set()
    for s in segments:
        left, right = s.meta["char_start"], s.meta["char_end"]
        assert s.text == body[left:right]
        assert 0 < len(s.text) <= 1000
        seen.update(range(left, right))
    assert all(i in seen for i, c in enumerate(body) if not c.isspace())


def test_gb18030_html_and_subtitles(tmp_path):
    path = tmp_path / "page.html"
    html = '<p>雪山</p><script src="outside">ignore</script><img alt="海洋">'
    path.write_bytes(html.encode("gb18030"))
    assert [s.text for s in extract(path)] == ["雪山\n海洋"]
    for suffix, sep in [("vtt", "."), ("srt", ",")]:
        sub = tmp_path / ("captions." + suffix)
        sub.write_text(
            f"WEBVTT\n\n1\n00:00:02{sep}300 --> 00:00:06{sep}040\n<i>日出</i>\n\n",
            encoding="utf8",
        )
        cue = next(extract(sub))
        assert (cue.text, cue.start, cue.end) == ("日出", 2.3, 6.04)


def test_webvtt_timestamps_preserve_words_and_cue_times(tmp_path):
    path = tmp_path / "captions.vtt"
    path.write_text(
        "WEBVTT\n\n00:00:01.000 --> 00:00:03.500\n"
        "<c>snow</c><00:00:01.250><c>fall</c> 日<00:02.100>出 &lt;00:02.500&gt;\n",
        encoding="utf8",
    )
    (cue,) = extract(path)
    assert (cue.text, cue.start, cue.end) == ("snowfall 日出 <00:02.500>", 1.0, 3.5)


def test_image_orientation_and_transparency(tmp_path):
    path = tmp_path / "alpha.png"
    img = Image.new("RGBA", (2000, 1000), (255, 0, 0, 0))
    exif = Image.Exif()
    exif[274] = 6
    img.save(path, exif=exif)
    seg = next(extract(path))
    with Image.open(BytesIO(seg.image)) as result:
        assert result.format == "JPEG"
        assert result.size == (640, 1280)
        assert min(result.getpixel((0, 0))) > 250
        assert not result.getexif()
    with pytest.raises(MediaError):
        list(extract(path, limits=Limits(pixels=100)))


def test_multipage_tiff(tmp_path):
    path = tmp_path / "pages.tiff"
    cover = Image.new("RGB", (48, 50), "green")
    cover.save(path, save_all=True, append_images=[Image.new("RGB", (100, 90), "red")])
    pages = list(extract(path))
    assert [(s.page, s.meta["width"]) for s in pages] == [(1, 48), (2, 100)]


def test_concurrent_pdf_page_boundaries_and_scans(tmp_path):
    from reportlab.pdfgen.canvas import Canvas

    path = tmp_path / "diagram.pdf"
    doc = Canvas(str(path), pagesize=(300, 200))
    doc.drawString(20, 50, "Wind farm")
    doc.showPage()
    doc.setFillColorRGB(1, 0, 0)
    doc.rect(0, 0, 300, 200, fill=1, stroke=0)
    doc.save()

    def render(_):
        return list(extract(path))

    with ThreadPoolExecutor(max_workers=3) as executor:
        for text, scan in executor.map(render, range(5)):
            assert text.text == "Wind farm"
            assert text.page == 1 and text.modality == "pdf"
            assert scan.page == 2 and not scan.text
            assert Image.open(BytesIO(scan.image)).getpixel((20, 20))[0] > 240
    with pytest.raises(MediaError, match="page budget"):
        list(extract(path, limits=Limits(pages=1)))


def test_office_documents_keep_native_positions_and_embedded_images(tmp_path):
    from docx import Document
    from openpyxl import Workbook
    from pptx import Presentation
    from pptx.util import Inches

    icon = tmp_path / "picture.png"
    Image.new("RGB", (64, 32), "orange").save(icon)
    doc = Document()
    doc.add_paragraph("Appendix A")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Annual revenue"
    table.cell(0, 1).text = "300"
    doc.add_picture(str(icon))
    path = tmp_path / "appendix.docx"
    doc.save(path)
    segments = list(extract(path))
    assert "Annual revenue\t300" in segments[0].text
    assert segments[-1].image and segments[-1].meta["block"] == 3

    book = Workbook()
    sheet = book.active
    sheet.title = "采购"
    sheet.append(["成本", 42])
    sheet.append([None])
    sheet.append(["发票", 88])
    hidden = book.create_sheet("hidden")
    hidden.sheet_state = "hidden"
    hidden.append(["Private"])
    path = tmp_path / "orders.xlsx"
    book.save(path)
    (data,) = extract(path)
    assert data.meta["sheet"] == "采购"
    assert data.meta["row_start"] == 1 and data.meta["row_end"] == 3
    assert data.text == "成本\t42\n发票\t88"

    deck = Presentation()
    deck.slides.add_slide(deck.slide_layouts[6])
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide.shapes.add_textbox(0, 0, Inches(3), Inches(1)).text = "Revenue"
    slide.shapes.add_picture(str(icon), Inches(3), Inches(1))
    path = tmp_path / "slides.pptx"
    deck.save(path)
    caption, picture = extract(path)
    assert caption.page == picture.page == 2
    assert caption.text == "Revenue" and picture.image


def _tone(rate, seconds, hz):
    return (np.sin(np.arange(int(rate * seconds)) * 2 * np.pi * hz / rate) * 16000).astype("<i2")


def _peak(audio):
    return np.argmax(np.abs(np.fft.rfft(audio))) * 16000 / len(audio)


def test_audio_windows_preserve_overlap_and_actual_duration(tmp_path):
    path = tmp_path / "tone.wav"
    raw = _tone(44100, 10.5, 440)
    with wave.open(str(path), "wb") as audio:
        audio.setparams((2, 2, 44100, 0, "NONE", ""))
        audio.writeframes(np.column_stack((raw, raw)).tobytes())
    one, two = extract(path)
    assert one.audio.dtype == np.float32 and one.audio.shape == (8 * 16000,)
    assert (one.start, one.end, two.start, two.end) == (0, 8, 7.5, 10.5)
    assert _peak(two.audio) == pytest.approx(440, abs=1)
    np.testing.assert_array_equal(one.audio[-8000:], two.audio[:8000])
    # Preview may read from a content-addressed path without an extension.
    stored = path.with_name("filehash")
    stored.write_bytes(path.read_bytes())
    clip = audio_clip(stored, 8.5, 12)
    assert len(clip) == 32000 and _peak(clip) == pytest.approx(440, abs=1)
    with pytest.raises(MediaError, match="30 seconds"):
        audio_clip(path, 0, 31)
    with pytest.raises(MediaError, match="duration"):
        list(extract(path, limits=Limits(seconds=6)))


def _movie(path, sound=True, cut=True, delay=0, seconds=4):
    with av.open(str(path), mode="w") as output:
        video = output.add_stream("mpeg4", rate=12)
        video.codec_context.width, video.codec_context.height, video.codec_context.pix_fmt = (
            128,
            96,
            "yuv420p",
        )
        if sound:
            audio = output.add_stream("pcm_s16le", rate=16000)
            audio.codec_context.layout = "mono"
        for second in range(seconds):
            rgb = (255, 0, 0) if second < 2 or not cut else (0, 0, 255)
            for n in range(12):
                img = Image.new("RGB", (128, 96), rgb)
                frame = av.VideoFrame.from_image(img)
                frame.pts = second * 12 + n
                for packet in video.encode(frame):
                    output.mux(packet)
            if sound and second >= delay:
                samples = _tone(16000, 1, 440 if second < 2 else 880)
                frame = av.AudioFrame.from_ndarray(samples[None, :], format="s16", layout="mono")
                frame.sample_rate = 16000
                frame.time_base = Fraction(1, 16000)
                frame.pts = second * 16000
                for packet in audio.encode(frame):
                    output.mux(packet)
        for packet in video.encode():
            output.mux(packet)
        if sound:
            for packet in audio.encode():
                output.mux(packet)


def test_video_color_cut_and_sync(tmp_path):
    path = tmp_path / "scenes.mkv"
    _movie(path)
    red, blue = extract(path)
    assert red.end == pytest.approx(2, abs=0.1)
    assert red.end == blue.start
    assert blue.end == pytest.approx(4, abs=0.001)
    assert red.meta["cut"] == "scene"
    assert _peak(red.audio) == pytest.approx(440, abs=1)
    assert _peak(blue.audio) == pytest.approx(880, abs=1)
    assert _peak(audio_clip(path, 2.5, 3.5)) == pytest.approx(880, abs=1)
    assert Image.open(BytesIO(red.image)).getpixel((30, 30))[0] > 240
    assert Image.open(BytesIO(blue.image)).getpixel((30, 30))[2] > 240
    for seg in (red, blue):
        assert seg.start <= seg.meta["frame_time"] < seg.end
        assert len(seg.frames) == len(seg.meta["frame_times"]) == 4
        assert all(seg.start <= t < seg.end for t in seg.meta["frame_times"])
        json.dumps(seg.meta)


def test_offset_sound_and_silent_video(tmp_path):
    path = tmp_path / "delayed.mkv"
    _movie(path, delay=1)
    first, second = extract(path)
    assert not first.audio[:15000].any()
    assert _peak(first.audio[16000:]) == pytest.approx(440, abs=1)
    assert _peak(second.audio) == pytest.approx(880, abs=1)
    path = tmp_path / "still.avi"
    _movie(path, sound=False, cut=False, seconds=6)
    first, second = extract(path)
    assert first.end == second.start == 4
    assert first.audio is None and audio_clip(path, 0, 1) is None
    assert len(first.frames) == 8
    with pytest.raises(MediaError, match="frame budget"):
        list(extract(path, limits=Limits(frames=2)))


@pytest.mark.parametrize(
    "suffix", [".vtt", ".txt", ".exe", ".jpg", ".pdf", ".mp4", ".xls", ".pptx"]
)
def test_bad_input_raises_media_error_without_leaking_path(tmp_path, suffix):
    path = tmp_path / ("private-path" + suffix)
    path.write_bytes(b"\x00\x01\x02\x03")
    with pytest.raises(MediaError) as error:
        list(extract(path))
    assert "private-path" not in str(error.value)


def test_budget_enforcement(tmp_path):
    assert ".pdf" in SUPPORTED_EXTENSIONS
    assert modality_for("source.WEBM") == "video"
    path = tmp_path / "doc.docx"
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as doc:
        doc.writestr("one", b"0" * 5000)
    with pytest.raises(MediaError, match="archive"):
        list(extract(path, limits=Limits(archive_bytes=1024)))
    path = tmp_path / "text.txt"
    path.write_text("a" * 5000)
    with pytest.raises(MediaError, match="budget"):
        list(extract(path, limits=Limits(text_bytes=40)))
    with pytest.raises(MediaError, match="budget"):
        list(extract(path, limits=Limits(segments=2)))


def _captioned_movie(tmp_path, fmt, payload):
    original = tmp_path / "original.mkv"
    path = tmp_path / "annotated.mkv"
    _movie(original, sound=False)
    with (
        av.open(str(path), mode="w") as out,
        av.open(BytesIO(payload), mode="r", format=fmt) as cues,
        av.open(str(original)) as source,
    ):
        video = out.add_stream_from_template(source.streams.video[0])
        caption = out.add_stream_from_template(cues.streams.subtitles[0])
        for inp, stream in ((source, video), (cues, caption)):
            for packet in inp.demux():
                if packet.pts is not None:
                    packet.stream = stream
                    out.mux(packet)
    return path


@pytest.mark.parametrize(
    ("fmt", "payload"),
    [
        ("srt", b"1\n00:00:01,000 --> 00:00:02,200\nA <i>crossing</i> cue\n\n"),
        (
            "webvtt",
            b"WEBVTT\n\n00:00:01.000 --> 00:00:02.200\nA <i>cross<00:00:01.250>ing</i> cue\n\n",
        ),
    ],
)
def test_embedded_cue_survives_visual_cut(tmp_path, fmt, payload):
    path = _captioned_movie(tmp_path, fmt, payload)
    first, second = extract(path)
    assert first.text == second.text == "A crossing cue"
    assert second.meta["subtitles"][0]["start"] == 1
    assert first.meta["subtitles"][0]["end"] == 2.2


def test_same_webvtt_voices_follow_a_cue_across_a_video_cut(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    who = Principal("local", frozenset({"*"}), True)
    payload = (
        "WEBVTT\n\n00:00:01.000 --> 00:00:02.200\n"
        "<v 林岚>周四能交海报吗？</v>\n<v 顾言>周四能交海报初稿。</v>\n\n"
    ).encode()
    path = _captioned_movie(tmp_path, "webvtt", payload)
    with closing(KnowledgeBase(tmp_path / "library")) as kb:
        doc = kb.ingest(who, path, "meeting")
        first, second = kb.segments(who, doc["id"])
        for segment in (first, second):
            rows = segment["meta"]["subtitles"]
            assert [row["voice"] for row in rows] == ["林岚", "顾言"]
            assert [row["text"] for row in rows] == ["周四能交海报吗？", "周四能交海报初稿。"]
            assert all((row["start"], row["end"]) == (1.0, 2.2) for row in rows)
        req = MomentQuoteRequest(phrase="周四能交海报", voice="顾言")
        results = locate_quotes(kb, who, req)["hits"]
        assert [h["evidence_id"] for h in results] == [first["id"], second["id"]]
        assert all(h["voice"] == "顾言" and h["quote"] == req.phrase for h in results)
        assert all(h["clipped"] and h["precision"] == "cue" for h in results)
        assert results[0]["start"] == 1.0
        assert results[0]["end"] == results[1]["start"] == pytest.approx(2, abs=0.1)
        assert results[1]["end"] == 2.2
        wrong = MomentQuoteRequest(phrase="海报初稿", voice="林岚")
        assert not locate_quotes(kb, who, wrong)["hits"]


def test_caption_upgrade_reprocesses_embedded_cues_but_skips_plain_video(tmp_path, monkeypatch):
    from omnimind._media import text

    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    who = Principal("local", frozenset({"*"}), True)
    payload = b"WEBVTT\n\n00:00:01.000 --> 00:00:02.200\n<v Alex>The north entrance.</v>\n\n"
    path = _captioned_movie(tmp_path, "webvtt", payload)
    plain = tmp_path / "original.mkv"
    with closing(KnowledgeBase(tmp_path / "library")) as kb:
        with monkeypatch.context() as old:
            old.setattr(text, "voice_turns", lambda raw, limit: [(raw, None)])
            old.setattr(kb, "_extractor_for", lambda *args: kb._extractor)
            uncaptioned = kb.ingest(who, plain, "meeting")
            first = kb.ingest(who, path, "meeting", tags=["guide"], title="Briefing")
        query = MomentQuoteRequest(phrase="north entrance", voice="Alex")
        assert not locate_quotes(kb, who, query)["hits"]
        old_id = kb.segments(who, first["id"])[0]["id"]
        assert kb.ingest(who, plain, "meeting") == uncaptioned
        current = kb.ingest(who, path, "meeting", keep_title=True, keep_tags=True)
        assert current["version"] == 2
        assert current["title"] == first["title"] and current["tags"] == first["tags"]
        assert current["sha256"] == first["sha256"]
        assert kb.ingest(who, path, "meeting", keep_title=True, keep_tags=True) == current
        assert not kb.evidence(who, old_id)["is_current"]
        hits = locate_quotes(kb, who, query)["hits"]
        assert len(hits) == 2 and all(hit["document_id"] == current["id"] for hit in hits)
        assert all(hit["voice"] == "Alex" and hit["version"] == 2 for hit in hits)


@pytest.mark.parametrize("pause", [False, True])
def test_adaptive_sound_boundaries(tmp_path, pause):
    path = tmp_path / "ambience.wav"
    gap = np.zeros(9600 if pause else 0, dtype="<i2")
    raw = np.concatenate((_tone(16000, 3.5, 261), gap, _tone(16000, 2.5, 523)))
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes(raw.tobytes())
    first, second = extract(path)
    assert first.end == second.start == pytest.approx(3.8 if pause else 3.5, abs=0.051)
    assert first.meta["cut"] == ("pause" if pause else "acoustic_change")
    restored = np.concatenate((first.audio, second.audio))
    assert np.allclose(restored, raw.astype(np.float32) / 32768)
