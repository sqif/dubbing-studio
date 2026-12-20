"""Audio buffers (numpy float32, 48 kHz): decode, trim, place, mix, write."""
from __future__ import annotations

import wave
from pathlib import Path
from typing import Sequence

import numpy as np

from . import media

SR = media.SAMPLE_RATE


def load(path: Path, sample_rate: int = SR, channels: int = 1) -> np.ndarray:
    """Decode any audio/video file to float32. Mono -> shape (n,), else (n, channels)."""
    raw = media.decode_audio_bytes(path, sample_rate=sample_rate, channels=channels)
    data = np.frombuffer(raw, dtype="<f4").astype(np.float32, copy=True)
    if channels > 1:
        data = data[: len(data) - len(data) % channels].reshape(-1, channels)
    return data


def save_wav(path: Path, samples: np.ndarray, sample_rate: int = SR) -> Path:
    """16-bit PCM WAV (values are clipped to [-1, 1])."""
    x = np.asarray(samples, dtype=np.float32)
    channels = 1 if x.ndim == 1 else x.shape[1]
    pcm = (np.clip(x, -1.0, 1.0) * 32767.0).round().astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())
    return path


def duration(x: np.ndarray, sample_rate: int = SR) -> float:
    return len(x) / float(sample_rate)


def trim_silence(x: np.ndarray, sample_rate: int = SR, threshold_db: float = -45.0,
                 window_sec: float = 0.01, pad_sec: float = 0.02) -> np.ndarray:
    """Remove leading and trailing silence (10 ms RMS windows below ``threshold_db`` dBFS)."""
    mono = x if x.ndim == 1 else x.mean(axis=1)
    if len(mono) == 0:
        return x[:0]
    win = max(1, int(window_sec * sample_rate))
    n_win = int(np.ceil(len(mono) / win))
    padded = np.zeros(n_win * win, dtype=np.float32)
    padded[: len(mono)] = mono
    rms = np.sqrt(np.mean(padded.reshape(n_win, win) ** 2, axis=1))
    loud = np.nonzero(rms > 10 ** (threshold_db / 20.0))[0]
    if len(loud) == 0:
        return x[:0]
    pad = int(pad_sec * sample_rate)
    start = max(0, loud[0] * win - pad)
    end = min(len(mono), (loud[-1] + 1) * win + pad)
    return x[start:end]


def fade_out(x: np.ndarray, sample_rate: int = SR, seconds: float = 0.05) -> np.ndarray:
    y = np.array(x, dtype=np.float32, copy=True)
    n = min(len(y), int(seconds * sample_rate))
    if n > 0:
        ramp = np.linspace(1.0, 0.0, n, dtype=np.float32)
        y[-n:] = y[-n:] * (ramp if y.ndim == 1 else ramp[:, None])
    return y


def trim_to(x: np.ndarray, seconds: float, sample_rate: int = SR, fade_sec: float = 0.05) -> np.ndarray:
    n = max(0, int(seconds * sample_rate))
    return fade_out(x[:n], sample_rate, fade_sec)


def fit_length(x: np.ndarray, n: int) -> np.ndarray:
    """Pad with zeros or cut to exactly ``n`` samples."""
    if len(x) >= n:
        return x[:n]
    shape = (n - len(x),) + x.shape[1:]
    return np.concatenate([x, np.zeros(shape, dtype=x.dtype)])


def place(buffer: np.ndarray, clip: np.ndarray, start_sec: float, limit_sec: float | None = None,
          sample_rate: int = SR) -> tuple[float, float]:
    """Add ``clip`` into ``buffer`` starting exactly at ``start_sec`` (sample-accurate), never past
    ``limit_sec``. Returns the (start, end) seconds actually used."""
    start = max(0, int(round(start_sec * sample_rate)))
    end = start + len(clip)
    if limit_sec is not None:
        end = min(end, int(round(limit_sec * sample_rate)))
    end = min(end, len(buffer))
    if end <= start:
        return start / sample_rate, start / sample_rate
    buffer[start:end] += clip[: end - start]
    return start / sample_rate, end / sample_rate


def rms_in(x: np.ndarray, regions: Sequence[tuple[float, float]], sample_rate: int = SR) -> float:
    mono = x if x.ndim == 1 else x.mean(axis=1)
    parts = [mono[int(a * sample_rate): int(b * sample_rate)] for a, b in regions if b > a]
    parts = [p for p in parts if len(p)]
    if not parts:
        return 0.0
    joined = np.concatenate(parts)
    return float(np.sqrt(np.mean(joined.astype(np.float64) ** 2)))


def loudness_gain(dub: np.ndarray, reference: np.ndarray, regions: Sequence[tuple[float, float]],
                  sample_rate: int = SR, lo: float = 0.3, hi: float = 3.0) -> float:
    """Gain that brings the dubbed voice to the original voice's level over the spoken regions."""
    ref = rms_in(reference, regions, sample_rate)
    got = rms_in(dub, regions, sample_rate)
    if ref <= 1e-6 or got <= 1e-6:
        return 1.0
    return float(max(lo, min(hi, ref / got)))


def mix(voice: np.ndarray, background: np.ndarray | None, n_samples: int) -> np.ndarray:
    """Stereo mix of the mono dubbed voice and the (stereo) background at its original level."""
    out = np.zeros((n_samples, 2), dtype=np.float32)
    v = fit_length(np.asarray(voice, dtype=np.float32), n_samples)
    out += v[:, None]
    if background is not None and len(background):
        bg = background if background.ndim == 2 else np.repeat(background[:, None], 2, axis=1)
        out += fit_length(bg.astype(np.float32), n_samples)[:, :2]
    return out


def peak_normalize(x: np.ndarray, ceiling: float = 0.98) -> np.ndarray:
    peak = float(np.max(np.abs(x))) if len(x) else 0.0
    if peak > ceiling:
        return (x * (ceiling / peak)).astype(np.float32)
    return x


def speaker_sample(voice: np.ndarray, regions: Sequence[tuple[float, float]], *, max_sec: float = 90.0,
                   gap_sec: float = 0.25, sample_rate: int = SR) -> np.ndarray:
    """Concatenate a speaker's lines (up to ``max_sec``) with short gaps, for voice cloning."""
    parts: list[np.ndarray] = []
    total = 0
    limit = int(max_sec * sample_rate)
    gap = np.zeros(int(gap_sec * sample_rate), dtype=np.float32)
    for a, b in regions:
        seg = voice[max(0, int((a - 0.05) * sample_rate)): int((b + 0.05) * sample_rate)]
        if not len(seg):
            continue
        room = limit - total
        if room <= 0:
            break
        seg = seg[:room]
        parts.extend([seg, gap])
        total += len(seg)
    if not parts:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(parts[:-1]).astype(np.float32)


def tone(seconds: float, freq: float = 440.0, amplitude: float = 0.3, sample_rate: int = SR) -> np.ndarray:
    n = max(1, int(round(seconds * sample_rate)))
    t = np.arange(n, dtype=np.float64) / sample_rate
    return (amplitude * np.sin(2 * np.pi * freq * t)).astype(np.float32)
