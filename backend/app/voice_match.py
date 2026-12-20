"""Free voice matching for speakers that can't be cloned.

1. Measure each original speaker's voice: median pitch (F0) and brightness (spectral centroid).
2. Pick the stock voice whose preview sounds closest (pitch first, then brightness).
3. Shift the generated speech's pitch to the speaker's pitch, keeping its length.

Everything here is local (NumPy + FFmpeg); nothing is paid for.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

import numpy as np

from . import media

log = logging.getLogger(__name__)

F0_MIN = 60.0
F0_MAX = 420.0
MAX_SHIFT_SEMITONES = 6.0     # beyond this a pitch shift sounds artificial
MIN_SHIFT_SEMITONES = 0.4     # smaller differences aren't worth processing
MIN_VOICED_FRAMES = 8


@dataclass
class VoiceProfile:
    f0: float          # median pitch, Hz
    centroid: float    # median spectral centroid of voiced frames, Hz
    voiced_frames: int

    def to_dict(self) -> dict:
        return {"f0": round(self.f0, 1), "centroid": round(self.centroid, 1),
                "voiced_frames": self.voiced_frames}


def _frame_f0(frame: np.ndarray, sr: int) -> Optional[float]:
    """Pitch of one frame by normalised autocorrelation (None when unvoiced)."""
    frame = frame - frame.mean()
    energy = float(np.dot(frame, frame))
    if energy <= 1e-8:
        return None
    n = len(frame)
    spec = np.fft.rfft(frame, 2 * n)
    ac = np.fft.irfft(spec * np.conj(spec))[:n]
    ac /= ac[0]
    lo, hi = int(sr / F0_MAX), min(int(sr / F0_MIN), n - 2)
    if hi <= lo + 2:
        return None
    lag = lo + int(np.argmax(ac[lo:hi]))
    if ac[lag] < 0.45:  # weak periodicity: noise, breath or a consonant
        return None
    # parabolic interpolation around the peak
    a, b, c = ac[lag - 1], ac[lag], ac[lag + 1]
    denom = a - 2 * b + c
    shift = 0.5 * (a - c) / denom if abs(denom) > 1e-12 else 0.0
    return sr / (lag + shift)


def profile(samples: np.ndarray, sr: int) -> Optional[VoiceProfile]:
    """Median pitch and brightness of the voiced parts of ``samples`` (mono float)."""
    if samples is None or len(samples) < sr // 4:
        return None
    x = samples.astype(np.float64)
    frame_len = int(0.04 * sr)
    hop = int(0.02 * sr)
    rms_all = math.sqrt(float(np.mean(x * x))) or 1e-9
    window = np.hanning(frame_len)
    freqs = np.fft.rfftfreq(frame_len, 1.0 / sr)
    f0s: list[float] = []
    cents: list[float] = []
    for start in range(0, len(x) - frame_len, hop):
        frame = x[start:start + frame_len]
        rms = math.sqrt(float(np.mean(frame * frame)))
        if rms < 0.3 * rms_all:
            continue
        f0 = _frame_f0(frame, sr)
        if f0 is None or not (F0_MIN <= f0 <= F0_MAX):
            continue
        f0s.append(f0)
        mag = np.abs(np.fft.rfft(frame * window))
        total = float(mag.sum())
        if total > 0:
            cents.append(float((freqs * mag).sum() / total))
    if len(f0s) < MIN_VOICED_FRAMES:
        return None
    return VoiceProfile(f0=float(np.median(f0s)), centroid=float(np.median(cents)) if cents else 0.0,
                        voiced_frames=len(f0s))


def speaker_profile(voice: np.ndarray, regions: Sequence[tuple[float, float]], sr: int,
                    max_sec: float = 60.0) -> Optional[VoiceProfile]:
    """Profile of one speaker from their speech regions in the separated voice track."""
    parts, total = [], 0.0
    for a, b in regions:
        i, j = max(0, int(a * sr)), min(len(voice), int(b * sr))
        if j > i:
            parts.append(voice[i:j])
            total += (j - i) / sr
        if total >= max_sec:
            break
    return profile(np.concatenate(parts), sr) if parts else None


def semitones(a_hz: float, b_hz: float) -> float:
    """How many semitones ``b`` is above ``a``."""
    return 12.0 * math.log2(b_hz / a_hz)


def distance(target: VoiceProfile, candidate: VoiceProfile) -> float:
    """Lower is closer: pitch difference in semitones, plus brightness difference (weighted)."""
    d = abs(semitones(target.f0, candidate.f0))
    if target.centroid > 0 and candidate.centroid > 0:
        d += 4.0 * abs(math.log2(candidate.centroid / target.centroid))
    return d


def shift_ratio(target: VoiceProfile, produced: VoiceProfile) -> Optional[float]:
    """Pitch ratio that moves ``produced`` onto ``target`` (None when not worth it)."""
    st = semitones(produced.f0, target.f0)
    if abs(st) < MIN_SHIFT_SEMITONES:
        return None
    if abs(st) > MAX_SHIFT_SEMITONES:
        # A gap this large is almost always a pitch-tracking slip (an octave error), not a real
        # difference; shifting would make the line sound wrong, so leave it as generated.
        return None
    return 2.0 ** (st / 12.0)


def pitch_shift(src: Path, dst: Path, ratio: float, sample_rate: int) -> Path:
    """Shift pitch by ``ratio`` keeping the duration (resample, then tempo back)."""
    new_rate = max(1000, int(round(sample_rate * ratio)))
    chain = f"asetrate={new_rate},aresample={sample_rate},{media.atempo_chain(1.0 / ratio)}"
    media.run_ffmpeg(["-i", src, "-af", chain, "-ar", sample_rate, "-c:a", "pcm_s16le", dst],
                     what="Matching the voice pitch")
    return dst
