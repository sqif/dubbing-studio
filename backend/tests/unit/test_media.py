"""Pure FFmpeg helpers (app/media.py); the ones that run FFmpeg are marked requires_ffmpeg."""
from fractions import Fraction

import pytest

from app import media

SILENCE_LOG = """
[silencedetect @ 0x1] silence_start: 0
[silencedetect @ 0x1] silence_end: 1.02 | silence_duration: 1.02
[silencedetect @ 0x1] silence_start: 3.5
[silencedetect @ 0x1] silence_end: 4.2 | silence_duration: 0.7
[silencedetect @ 0x1] silence_start: 5.9
"""


def test_parse_silencedetect_and_speech_intervals():
    silences = media.parse_silencedetect(SILENCE_LOG)
    assert silences == [(0.0, 1.02), (3.5, 4.2), (5.9, None)]
    assert media.speech_intervals(silences, 6.0) == [(1.02, 3.5), (4.2, 5.9)]
    assert media.speech_intervals([(0.0, 1.0), (1.2, None)], 3.0) == []  # 0.2 s < 0.3 s


def test_atempo_chain_keeps_each_stage_in_range():
    assert media.atempo_chain(1.25) == "atempo=1.250000"
    assert media.atempo_chain(0.25) == "atempo=0.500000,atempo=0.500000"
    assert media.atempo_chain(3.0).count("atempo") == 2
    with pytest.raises(ValueError):
        media.atempo_chain(0)


def test_choose_fps():
    assert media.choose_fps("30000/1001", "30000/1001") == Fraction(30000, 1001)
    assert media.choose_fps("90000/1", "30/1") == Fraction(30)
    assert media.choose_fps("60/1", "29/1") == Fraction(29)  # VFR phone clip
    assert media.choose_fps("0/0", "0/0") == Fraction(25)


def test_escape_filter_path():
    assert media.escape_filter_path("C:\\jobs\\a b\\burn.srt") == "'C\\:/jobs/a b/burn.srt'"
    assert media.escape_filter_path("burn.srt") == "'burn.srt'"
    with pytest.raises(ValueError):
        media.escape_filter_path("it's.srt")


@pytest.mark.requires_ffmpeg
def test_probe_generated_clip(make_video):
    info = media.probe(make_video("a.mp4", duration=2.0))
    assert info.has_video and info.has_audio
    assert (info.width, info.height) == (320, 240)
    assert info.duration == pytest.approx(2.0, abs=0.1)
    assert info.fps_str == "25/1"


@pytest.mark.requires_ffmpeg
def test_cut_and_concat_are_frame_exact(make_video, tmp_path):
    src = make_video("b.mp4", duration=3.0)
    a = media.cut_frames(src, tmp_path / "a.mp4", 0, 30, "25/1", 320, 240)
    b = media.cut_frames(src, tmp_path / "b2.mp4", 30, 45, "25/1", 320, 240)
    joined = media.concat_videos([a, b], tmp_path / "j.mp4", tmp_path / "list.txt")
    assert media.count_frames(a) == 30 and media.count_frames(b) == 45
    assert media.count_frames(joined) == 75
