"""WebVTT / SRT output (app/subtitles.py)."""
from app.subtitles import RLM, build_cues, format_timestamp, to_srt, to_vtt, wrap_text


def seg(start, end, text, dub_start=None, dub_end=None):
    return {"start": start, "end": end, "translated_text": text,
            "dub_start": start if dub_start is None else dub_start,
            "dub_end": end if dub_end is None else dub_end}


def test_timestamps():
    assert format_timestamp(3723.4567, "vtt") == "01:02:03.457"
    assert format_timestamp(1.2, "srt") == "00:00:01,200"
    assert format_timestamp(-1) == "00:00:00.000"


def test_wrap_balances_two_lines():
    lines = wrap_text("This is a fairly long subtitle line that needs to wrap somewhere")
    assert len(lines) == 2 and all(len(line) <= 42 for line in lines)
    assert abs(len(lines[0]) - len(lines[1])) <= 10
    assert wrap_text("short") == ["short"]


def test_cues_use_dub_times_and_never_overlap():
    cues = build_cues([seg(1.0, 3.0, "One", 1.0, 2.9), seg(3.0, 3.2, "Two", 3.0, 3.2),
                       seg(3.5, 5.0, "Three"), {"dub_start": None, "dub_end": None,
                                                 "translated_text": "silent"}], "fr")
    assert [c.lines for c in cues] == [["One"], ["Two"], ["Three"]]
    assert cues[0].end == 2.9
    assert cues[1].end < cues[2].start  # stretched to the minimum length but not into the next cue


def test_arabic_lines_are_wrapped_in_rlm():
    text = "هذا هو السطر رقم 1. نعم نعم نعم نعم نعم نعم نعم نعم"
    cues = build_cues([seg(0.0, 2.0, text)], "ar")
    assert len(cues[0].lines) == 2
    for line in cues[0].lines:
        assert line.startswith(RLM) and line.endswith(RLM)
    assert all(not line.startswith(RLM) for line in build_cues([seg(0, 2, "Bonjour")], "fr")[0].lines)


def test_vtt_and_srt_format():
    cues = build_cues([seg(1.2, 3.79, "A <b> & c")], "en")
    vtt = to_vtt(cues)
    assert vtt.startswith("WEBVTT\n\n1\n00:00:01.200 --> 00:00:03.790\n")
    assert "A &lt;b&gt; &amp; c" in vtt
    srt = to_srt(cues)
    assert srt.startswith("1\n00:00:01,200 --> 00:00:03,790\nA <b> & c\n")
