"""Explicit voice annotations belong to individual WebVTT turns, never the quote text."""

from io import BytesIO

import av
import pytest

from omnimind._media.subtitles import annotated, select_track
from omnimind.media import Limits, MediaError, extract
from omnimind.types import Segment


def _captions(*bodies, fmt="webvtt"):
    header = "WEBVTT\n\n" if fmt == "webvtt" else ""
    timing = "00:00:01.250 --> 00:00:03.500"
    if fmt == "srt":
        timing = timing.replace(".", ",")
    return (
        header + "".join(f"{i}\n{timing}\n{body}\n\n" for i, body in enumerate(bodies, 1))
    ).encode()


def _read(tmp_path, *bodies, fmt="webvtt", limits=Limits()):
    path = tmp_path / ("track.vtt" if fmt == "webvtt" else "track.srt")
    path.write_bytes(_captions(*bodies, fmt=fmt))
    return list(extract(path, limits=limits))


def _embedded(body, fmt="webvtt", limits=Limits()):
    # Demux actual text packets and join them across a cut inside the cue.
    with av.open(BytesIO(_captions(body, fmt=fmt)), mode="r", format=fmt) as container:
        index = select_track(container)
        assert index is not None
        scenes = iter([Segment(start=0.0, end=2.0), Segment(start=2.0, end=4.0)])
        return list(annotated(scenes, container, index, 0.0, limits))


@pytest.mark.parametrize(
    ("body", "voice", "words"),
    [
        ("<v 林老师>请看这一页。", "林老师", "请看这一页。"),
        ("<v.team.lead\t 林  \t老师  >一行\n两行</v>", "林 老师", "一行\n两行"),
        ("<v.r&amp;d Jos&eacute; &#x738B;>开始</v>", "José 王", "开始"),
        (
            "<v S&amp;T&#9; 组><i><c.green>日</c><00:01.900>出</i> &amp; 海</v>",
            "S&T 组",
            "日出 & 海",
        ),
        (
            "<v A &lt;B&gt;><lang en><b>snow<00:00:02.100>fall</b></lang> &lt;00:01.990&gt;</v>",
            "A <B>",
            "snowfall <00:01.990>",
        ),
        ("<v " + "甲" * 80 + ">原话</v>", "甲" * 80, "原话"),
    ],
)
def test_explicit_voice_is_separate_from_rendered_words(tmp_path, body, voice, words):
    [cue] = _read(tmp_path, body)
    assert (cue.start, cue.end, cue.text) == (1.25, 3.5, words)
    assert cue.meta["voice"] == voice and cue.meta["cue_index"] == 0
    assert cue.meta["kind"] == "subtitle"


def test_closed_turns_and_cues_at_the_same_time_have_independent_indices(tmp_path):
    segments = _read(
        tmp_path,
        "<v 甲>开会</v>\n<v 乙>确认</v><v 乙>收到</v>",
        "<v 乙>继续</v>",
        "没有署名。",
    )
    assert [(s.meta.get("voice"), s.text) for s in segments] == [
        ("甲", "开会"),
        ("乙", "确认"),
        ("乙", "收到"),
        ("乙", "继续"),
        (None, "没有署名。"),
    ]
    assert [s.meta["cue_index"] for s in segments] == list(range(5))
    assert {(s.start, s.end) for s in segments} == {(1.25, 3.5)}


def test_continuation_chunks_keep_the_turn_identity_and_local_offsets(tmp_path):
    long_line = "一" * 1200 + "最后一句"
    first, second, next_turn = _read(tmp_path, f"<v 甲>{long_line}</v><v 乙>结束</v>")
    for segment in (first, second):
        meta = segment.meta
        assert meta["cue_index"] == 0 and meta["voice"] == "甲"
        assert long_line[meta["char_start"] : meta["char_end"]] == segment.text
    assert (next_turn.meta["cue_index"], next_turn.meta["voice"]) == (1, "乙")


@pytest.mark.parametrize(
    ("body", "visible"),
    [
        ("开头<v 甲>中间</v>末尾", ["开头", "中间", "末尾"]),
        ("<v 甲>开头<v 乙>中间</v>末尾</v>", ["开头", "中间", "末尾"]),
        ("<v 甲>一句</v><v 乙>另一句", ["一句", "另一句"]),
        ("<v 甲>一句<v 乙>另一句</v>", ["一句", "另一句"]),
        ("<v 甲>内部</v extra>外部", ["内部", "外部"]),
        ("<v 甲>内部</V>外部", ["内部", "外部"]),
        ("<v 甲/>外部", ["外部"]),
        ("<i><v 甲>文字</v></i>", ["文字"]),
        ("<v 甲><b>文字</i></v>", ["文字"]),
        ("<v 甲><i>文字</v>", ["文字"]),
        ("<v >无名</v>", ["无名"]),
        ("<v. 甲>没有类名</v>", ["没有类名"]),
        ("<v 甲&#10;乙>换行</v>", ["换行"]),
        ("<v 甲&#1;乙>控制符</v>", ["控制符"]),
        ("<v 甲&notit;乙>未知实体</v>", ["未知实体"]),
        ("<v 甲&amp乙>缺少分号</v>", ["缺少分号"]),
        ("<v Tom & Sam>没有转义</v>", ["没有转义"]),
        ("<v.r&d 甲>类名没有转义</v>", ["类名没有转义"]),
        ("<v.a&bad; 甲>类名含未知实体</v>", ["类名含未知实体"]),
        ("<v 甲\n乙>换行</v>", ["换行"]),
        ("<v " + "乙" * 81 + ">超长</v>", ["超长"]),
        ("甲：这只是正文", ["甲：这只是正文"]),
        ("&lt;v 甲&gt;文字&lt;/v&gt;", ["<v 甲>文字</v>"]),
    ],
)
def test_uncertain_or_literal_markup_does_not_attribute_words(tmp_path, body, visible):
    cues = _read(tmp_path, body)
    assert all("voice" not in cue.meta for cue in cues)
    assert [cue.text for cue in cues] == visible


def test_note_blocks_cannot_become_quoted_speech(tmp_path):
    path = tmp_path / "review.vtt"
    timing = "00:00:01.250 --> 00:00:03.500"
    path.write_bytes(
        (
            f"WEBVTT\n\nNOTE\n{timing}\n<v 甲>删除</v>\n\n"
            f"NOTE\t待确认\n{timing}\n<v 乙>校对</v>\n\n"
            f"NOTEBOOK\n{timing}\n<v 丙>实际发言</v>\n"
        ).encode()
    )
    [cue] = extract(path)
    assert (cue.text, cue.meta["voice"], cue.meta["cue_index"]) == ("实际发言", "丙", 0)


def test_embedded_turns_carry_whole_cue_times_across_a_scene_cut():
    for scene in _embedded("<v.host S&amp;T><i>日<00:02.000>出</i></v>\n<v 客人>日落</v>"):
        assert scene.meta["subtitles"] == [
            {"start": 1.25, "end": 3.5, "text": "日出", "voice": "S&T"},
            {"start": 1.25, "end": 3.5, "text": "日落", "voice": "客人"},
        ]
        assert scene.text == "日出\n日落" and "voice" not in scene.meta
    for scene in _embedded("<v 主持>你好</v>没有署名"):
        assert [row["text"] for row in scene.meta["subtitles"]] == ["你好", "没有署名"]
        assert all("voice" not in row for row in scene.meta["subtitles"])


def test_srt_text_never_implies_webvtt_attribution(tmp_path):
    first, second = _read(tmp_path, "<v 主持>原话</v>", "主持：下一句", fmt="srt")
    assert (first.text, second.text) == ("原话", "主持：下一句")
    assert [s.meta["cue_index"] for s in (first, second)] == [0, 1]
    assert all("voice" not in s.meta for s in (first, second))
    for scene in _embedded("<v 主持>原话</v>", fmt="srt"):
        assert scene.meta["subtitles"] == [{"start": 1.25, "end": 3.5, "text": "原话"}]


def test_splitting_does_not_bypass_limits(tmp_path):
    two = "<v 甲>日出</v><v 乙>日落</v>"
    with pytest.raises(MediaError, match="budget"):
        _read(tmp_path, two, limits=Limits(segments=1))
    with pytest.raises(MediaError, match="budget"):
        _embedded(two, limits=Limits(rows=1))
    with pytest.raises(MediaError, match="budget"):
        _embedded("<v 甲>日出</v>" * 129)
