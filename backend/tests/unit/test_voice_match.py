"""Pitch measurement, voice ranking and pitch shifting used for free voice matching."""
import numpy as np
import pytest

from app import audio, voice_match

SR = audio.SR


def voiced(f0: float, seconds: float = 2.0, bright: float = 1.0) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    x = sum((bright ** k) / k * np.sin(2 * np.pi * f0 * k * t) for k in range(1, 12))
    return (0.3 * x / np.max(np.abs(x))).astype(np.float32)


@pytest.mark.parametrize("f0", [95.0, 130.0, 210.0])
def test_profile_measures_pitch(f0):
    prof = voice_match.profile(voiced(f0), SR)
    assert prof is not None and abs(prof.f0 - f0) / f0 < 0.03


def test_profile_ignores_silence():
    assert voice_match.profile(np.zeros(SR * 2, dtype=np.float32), SR) is None


def test_distance_prefers_closer_pitch():
    target = voice_match.profile(voiced(110.0), SR)
    near = voice_match.profile(voiced(118.0), SR)
    far = voice_match.profile(voiced(200.0), SR)
    assert voice_match.distance(target, near) < voice_match.distance(target, far)


def test_shift_ratio_skips_tiny_and_implausible_changes():
    t = voice_match.VoiceProfile(f0=100.0, centroid=0, voiced_frames=50)
    assert voice_match.shift_ratio(t, voice_match.VoiceProfile(101.0, 0, 50)) is None
    assert voice_match.shift_ratio(t, voice_match.VoiceProfile(200.0, 0, 50)) is None  # octave slip
    r = voice_match.shift_ratio(t, voice_match.VoiceProfile(119.0, 0, 50))
    assert r == pytest.approx(100.0 / 119.0, rel=1e-6)


def test_pitch_shift_moves_pitch_and_keeps_length(tmp_path):
    src = audio.save_wav(tmp_path / "in.wav", voiced(160.0))
    ratio = 120.0 / 160.0
    out = audio.load(voice_match.pitch_shift(src, tmp_path / "out.wav", ratio, SR), SR, 1)
    prof = voice_match.profile(out, SR)
    assert prof is not None and abs(prof.f0 - 120.0) < 6.0
    assert abs(len(out) / SR - 2.0) < 0.05
