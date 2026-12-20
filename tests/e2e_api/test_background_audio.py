"""The background is kept, the original voice is replaced and the dubbed voice is where the lines are.

Measured with FFmpeg `volumedetect` (RMS, dBFS) after band filters, on the input and on each
language's result. Levels of the input (measured with FFmpeg 9.1, see make_samples.py):

* 110 Hz background through LOW_BAND (3x lowpass 200 Hz): -30.2 dBFS, whole file and in the
  background-only window 27.2-29.5 s. If the backend dropped the background, the result would
  only have the dubbed 440 Hz tone there, attenuated ~42 dB by LOW_BAND (below -60 dBFS), or
  digital silence (-91 dBFS) in the background-only window. Allowing a 15 dB drop covers mixing
  with amix normalisation (-6 dB), mild ducking/gain staging and codec loss, and is still more
  than 15 dB above what a dropped background gives.
* 1000 Hz "speech" through VOICE_BAND: -9.0 dBFS in every line. The mock background stem
  (lowpass 300 Hz) keeps it at -30 dBFS, so a replaced voice is ~21 dB lower; a pipeline that
  mixed the original audio back in would lose at most ~6 dB. Required: at least 12 dB lower.
* 440 Hz band in the lines: -43.6 dBFS in the input (filter skirt of the other tones). The mock
  TTS tone must lift it to at least -40 dBFS and 10 dB above the input, and stay at least 15 dB
  above the result's own 440 Hz band in the background-only window.
"""
from __future__ import annotations

import pytest

import make_samples
from api_helpers import LANGS
from media_tools import mean_volume

LOW_BAND = "lowpass=f=200,lowpass=f=200,lowpass=f=200"
TONE_BAND = "bandpass=f=440:width_type=q:width=4,bandpass=f=440:width_type=q:width=4"
VOICE_BAND = "bandpass=f=1000:width_type=q:width=4,bandpass=f=1000:width_type=q:width=4"

BACKGROUND_MAX_DROP_DB = 15.0
VOICE_MIN_DROP_DB = 12.0
TONE_MIN_DBFS = -40.0
TONE_MIN_RISE_DB = 10.0
TONE_OVER_GAP_DB = 15.0
GAP = make_samples.BACKGROUND_ONLY_WINDOW

per_language = pytest.mark.parametrize("lang", LANGS)


def _tone_window(seg: dict) -> tuple:
    # every mock TTS clip is >= len("This is line N.")/14 = 1.07 s long, so the first 0.8 s
    # after dub_start always hold the tone
    start = float(seg["dub_start"]) + 0.1
    return start, start + 0.7


@pytest.fixture(scope="module")
def source_levels(media) -> dict:
    src = media.sample_mp4
    return {
        "low_all": mean_volume(src, filters=LOW_BAND),
        "low_gap": mean_volume(src, *GAP, filters=LOW_BAND),
        "voice": [mean_volume(src, a + 0.2, b - 0.2, filters=VOICE_BAND)
                  for a, b in make_samples.SPEECH_INTERVALS],
    }


@per_language
def test_background_music_is_kept(dub_runs, source_levels, lang):
    entry = dub_runs(lang)
    entry.require_completed()
    whole = mean_volume(entry.result_path, filters=LOW_BAND)
    gap = mean_volume(entry.result_path, *GAP, filters=LOW_BAND)
    assert whole >= source_levels["low_all"] - BACKGROUND_MAX_DROP_DB, (
        f"110 Hz background: {whole:.1f} dBFS in the result vs {source_levels['low_all']:.1f} in the "
        f"input (allowed drop {BACKGROUND_MAX_DROP_DB} dB)")
    assert gap >= source_levels["low_gap"] - BACKGROUND_MAX_DROP_DB, (
        f"110 Hz background between lines ({GAP[0]}-{GAP[1]} s): {gap:.1f} dBFS vs "
        f"{source_levels['low_gap']:.1f} in the input")


@per_language
def test_original_voice_is_replaced(dub_runs, source_levels, lang):
    entry = dub_runs(lang)
    entry.require_completed()
    problems = []
    for (a, b), before in zip(make_samples.SPEECH_INTERVALS, source_levels["voice"]):
        after = mean_volume(entry.result_path, a + 0.2, b - 0.2, filters=VOICE_BAND)
        if after > before - VOICE_MIN_DROP_DB:
            problems.append(f"{a}-{b} s: 1000 Hz voice {after:.1f} dBFS, input {before:.1f} dBFS")
    assert not problems, (f"the original voice should be at least {VOICE_MIN_DROP_DB} dB lower "
                          "after dubbing:\n" + "\n".join(problems))


@per_language
def test_dubbed_voice_plays_during_each_line(dub_runs, media, lang):
    entry = dub_runs(lang)
    entry.require_completed()
    gap = mean_volume(entry.result_path, *GAP, filters=TONE_BAND)
    problems = []
    for seg in entry.transcript["segments"]:
        a, b = _tone_window(seg)
        level = mean_volume(entry.result_path, a, b, filters=TONE_BAND)
        before = mean_volume(media.sample_mp4, a, b, filters=TONE_BAND)
        if level < TONE_MIN_DBFS or level < before + TONE_MIN_RISE_DB or level < gap + TONE_OVER_GAP_DB:
            problems.append(f"line {seg.get('index')} ({a:.2f}-{b:.2f} s): 440 Hz {level:.1f} dBFS "
                            f"(input {before:.1f}, background-only window {gap:.1f})")
    assert not problems, "dubbed 440 Hz tone missing or too quiet:\n" + "\n".join(problems)
