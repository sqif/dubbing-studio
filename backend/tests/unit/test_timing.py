"""The fitting decisions in app/timing.py, with fake clips (a clip is just its duration)."""
from __future__ import annotations

import pytest

from app import timing
from app.providers.mock import mock_expand


class FakeTts:
    """Duration = len(text) / chars_per_sec / speed (optionally off by ``native_error``)."""

    def __init__(self, chars_per_sec=14.0, native_error=1.0):
        self.cps = chars_per_sec
        self.native_error = native_error
        self.calls = []

    def synthesize(self, text, speed):
        self.calls.append((text, speed))
        d = len(text) / self.cps / speed
        return d * (self.native_error if speed != 1.0 else 1.0)


def fit(text, slot, room=None, *, tts=None, shorten=None, expand=None, native=None, language="en"):
    tts = tts or FakeTts()
    calls = {"shorten": [], "expand": [], "tempo": []}

    def _shorten(t, n):
        calls["shorten"].append(n)
        return shorten(t, n) if shorten else t

    def _expand(t, n):
        calls["expand"].append(n)
        return expand(t, n) if expand else t

    def _tempo(clip, tempo):
        calls["tempo"].append(tempo)
        return clip / tempo

    result = timing.fit_line(
        text, slot, room if room is not None else slot + 1.0,
        synthesize=tts.synthesize, duration_of=lambda c: c, change_tempo=_tempo,
        shorten=_shorten, expand=_expand if expand is not False else None,
        trim_to=lambda clip, s: min(clip, s), language=language, native_speed=native,
    )
    return result, calls, tts


def end_offset(result, slot):
    return abs(result.duration - slot)


def test_char_budget_uses_language_rate():
    assert timing.char_budget(2.0, "en") == 30
    assert timing.char_budget(2.0, "ar") == 26
    assert timing.char_budget(0.1, "fr") == 6  # minimum


def test_shorten_budget():
    assert timing.shorten_budget(40, 2.0, 4.0) == 19  # 40 * 0.5 * 0.95
    assert timing.shorten_budget(10, 1.0, 100.0) == 3  # floor


def test_room_for_line_stops_before_next_line():
    assert timing.room_for_line(1.0, 3.0, 4.0, 10.0) == pytest.approx(4.0 - 0.05 - 1.0)
    assert timing.room_for_line(1.0, 3.0, None, 3.5) == pytest.approx(2.5)
    # cross-talk: next line starts before this one ends -> stay in own slot
    assert timing.room_for_line(1.0, 3.0, 2.0, 10.0) == pytest.approx(2.0)


def test_keeps_a_line_that_already_fits():
    result, calls, _ = fit("x" * 29, 2.0)  # 2.07 s for a 2.0 s slot
    assert calls["tempo"] == [] and result.tempo == 1.0
    assert end_offset(result, 2.0) <= 0.15


def test_speeds_up_up_to_125_percent():
    result, calls, _ = fit("x" * 34, 2.0)  # 2.43 s -> tempo 1.21
    assert calls["tempo"] == [pytest.approx(34 / 14 / 2.0)]
    assert result.duration == pytest.approx(2.0)
    assert result.tempo == pytest.approx(1.214, abs=1e-3)
    assert calls["shorten"] == []


def test_native_speed_is_fine_tuned_with_atempo():
    tts = FakeTts(native_error=1.06)  # the provider's speed control is 6 % off
    result, calls, tts = fit("x" * 33, 2.0, tts=tts, native=(0.7, 1.2))
    assert any(speed != 1.0 for _, speed in tts.calls)
    assert len(calls["tempo"]) == 1  # residual correction
    assert result.duration == pytest.approx(2.0, abs=0.01)


def test_rewrites_a_line_that_is_far_too_long():
    result, calls, _ = fit("x" * 56, 2.0, shorten=lambda t, n: t[:n])  # 4.0 s, needs 2x
    assert calls["shorten"] == [26]  # floor(56 * 2/4 * 0.95)
    assert result.rewrites == 1
    assert len(result.text) == 26
    assert end_offset(result, 2.0) <= 0.15


def test_speeds_up_to_140_percent_and_overflows_when_rewrites_fail():
    result, calls, _ = fit("x" * 46, 2.0, room=3.0)  # 3.29 s; shorten returns the same text
    assert result.rewrites == timing.MAX_REWRITES
    assert calls["shorten"] == [26]  # asked once; an unchanged answer stops further rewrites
    assert calls["tempo"] == [pytest.approx(1.4)]
    assert result.duration == pytest.approx(46 / 14 / 1.4)  # 2.35 s > 2.0 + 0.15
    assert result.overflow and not result.trimmed


def test_trims_only_as_last_resort():
    result, _, _ = fit("x" * 70, 2.0, room=2.2)  # 5 s, 3.57 s after 1.4x, room 2.2 s
    assert result.trimmed
    assert result.duration == pytest.approx(2.2)


def test_slows_down_a_slightly_short_line():
    result, calls, _ = fit("x" * 25, 2.0)  # 1.79 s
    assert calls["tempo"] == [pytest.approx(25 / 14 / 2.0)]
    assert result.duration == pytest.approx(2.0)
    assert calls["expand"] == []


def test_never_slows_below_085():
    result, calls, _ = fit("x" * 14, 2.0, expand=False)  # 1.0 s
    assert calls["tempo"] == [pytest.approx(0.85)]
    assert result.duration == pytest.approx(1.0 / 0.85)


def test_expands_a_line_that_is_far_too_short():
    # Mock mode: "This is line 1." is 1.07 s in a 2.5 s slot. After 0.85x it would still end
    # 1.24 s early, so the fitter asks for a fuller line (budget 38 chars) and fits that.
    text = "This is line 1."
    result, calls, _ = fit(text, 2.5, expand=lambda t, n: mock_expand(t, n, "en"))
    assert calls["expand"] == [timing.char_budget(2.5, "en")]
    assert result.text.startswith(text) and len(result.text) >= 38
    assert result.rewrites == 1
    assert end_offset(result, 2.5) <= 0.3


@pytest.mark.parametrize("lang,sentence", [
    ("ar", "هذا هو السطر رقم 3."), ("fr", "Ceci est la ligne 3."), ("ru", "Это строка номер 3."),
    ("es", "Esta es la línea 3."), ("en", "This is line 3."),
])
@pytest.mark.parametrize("slot", [1.5, 2.5, 3.5, 4.5])
def test_mock_lines_end_within_03s_in_every_language(lang, sentence, slot):
    result, _, _ = fit(sentence, slot, expand=lambda t, n: mock_expand(t, n, lang), language=lang)
    assert result.text.startswith(sentence)
    assert end_offset(result, slot) <= 0.3


def test_expansion_that_is_not_longer_keeps_the_slowed_clip():
    result, calls, _ = fit("x" * 14, 2.5, expand=lambda t, n: t)
    assert len(calls["expand"]) == 1
    assert result.duration == pytest.approx(1.0 / 0.85)


def test_rewrites_are_capped_across_shorten_and_expand():
    # expand overshoots (too long) -> shorten undershoots -> no third rewrite.
    result, calls, _ = fit("x" * 10, 3.0, expand=lambda t, n: "x" * 120,
                           shorten=lambda t, n: "x" * 10)
    assert len(calls["expand"]) + len(calls["shorten"]) <= timing.MAX_REWRITES
    assert result.rewrites <= timing.MAX_REWRITES


def test_line_timing_offsets():
    t = timing.line_timing(1.2, 3.85, 2.59)
    assert t == {"dub_start": 1.2, "dub_end": 3.79, "start_offset": 0.0, "end_offset": 0.06}


def test_summarize_metrics():
    lines = [
        {"start_offset": 0.0, "end_offset": 0.1, "dub_end": 2.0},
        {"start_offset": 0.0, "end_offset": 0.3, "dub_end": 5.0},
        {"start_offset": None, "end_offset": None, "dub_end": None},  # silent line
    ]
    m = timing.summarize_metrics(lines, 0.723)
    assert m == {"lines": 3, "max_start_offset": 0.0, "max_end_offset": 0.3,
                 "mean_end_offset": 0.2, "lipsync_coverage": 0.723}
