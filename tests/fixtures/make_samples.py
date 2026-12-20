#!/usr/bin/env python3
"""Generate the test media for the end-to-end tests.

    python tests/fixtures/make_samples.py [OUT_DIR] [--force]
    python tests/fixtures/make_samples.py --simulate     # level analysis only, no FFmpeg needed

Default OUT_DIR is tests/.cache/media (gitignored). Existing files are reused unless --force or
FIXTURE_VERSION changed. Importable: `ensure_samples(out_dir)` returns the paths.

What gets generated
-------------------
sample_30s.mp4   30 s, 1280x720, 30 fps, H.264 + AAC 48 kHz stereo. Picture: FFmpeg `testsrc2`
                 (no face). Audio, synthesised sample-exactly in Python and encoded by FFmpeg:
                   * background: 110 Hz sine, peak 0.05 (-26.0 dBFS, RMS -29.0 dBFS), all 30 s
                   * "speech": 1000 Hz sine, peak 0.5 (-6.0 dBFS), only in SPEECH_INTERVALS,
                     silent (background only) between them.
sample_30s.mov   the same streams remuxed into a QuickTime container.
no_speech.mp4    8 s, background tone only            -> job fails with NO_SPEECH
no_audio.mp4     5 s, no audio stream                 -> 422 NO_AUDIO_TRACK
long_12s.mp4     12 s, three speech lines             -> 422 VIDEO_TOO_LONG with MAX_DURATION_SEC=10
not_a_video.txt  plain text                           -> 415 UNSUPPORTED_FILE
fake.mp4         plain text with an .mp4 name         -> 415 UNSUPPORTED_FILE

Why these levels (the mock pipeline of docs/API_CONTRACT.md)
------------------------------------------------------------
Mock separation is a band split at 300 Hz and mock speech-to-text runs
`silencedetect=noise=-30dB:d=0.35` on the `highpass=f=300` voice stem. FFmpeg's default
highpass is a 2-pole biquad with Q=0.707, which attenuates 110 Hz by 17.5 dB, so the background
peak in the voice stem is 0.05 * 0.133 = -43.5 dBFS in theory: 13.5 dB below the -30 dB threshold
(still 5.3 dB below it with a 1-pole highpass). Measured on the encoded file with FFmpeg 9.1:
-41.9 dBFS in every gap, an 11.9 dB margin. The 1000 Hz "speech" passes the highpass unchanged at
-6 dBFS, 24 dB above the threshold. Every gap is >= 0.7 s (> d=0.35) and every line >= 2.5 s
(> 0.3), so the mock finds exactly six lines. The lowpass=f=300 background stem keeps the
110 Hz tone (-0.1 dB). `--simulate` re-computes all of this with the same biquads as FFmpeg,
and every generated file is checked with the real FFmpeg filters after encoding.
"""
from __future__ import annotations

import argparse
import array
import json
import math
import os
import re
import sys
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import media_tools  # noqa: E402

FIXTURE_VERSION = "1"
DEFAULT_OUT_DIR = HERE.parent / ".cache" / "media"

# --- picture -----------------------------------------------------------------------------
WIDTH, HEIGHT, FPS = 1280, 720, 30
VIDEO_BITRATE = "2M"  # keeps sample_30s.mp4 around 8 MB: far above the 1 MB FILE_TOO_LARGE limit

# --- sound -------------------------------------------------------------------------------
SAMPLE_RATE = 48_000
BACKGROUND_HZ = 110.0
BACKGROUND_AMPLITUDE = 0.05  # peak; -26.0 dBFS peak, -29.0 dBFS RMS
SPEECH_HZ = 1000.0
SPEECH_AMPLITUDE = 0.5  # peak; -6.0 dBFS

SAMPLE_DURATION = 30.0
#: (start, end) in seconds of every "spoken line" in sample_30s.mp4 / .mov
SPEECH_INTERVALS: tuple = (
    (1.0, 3.5),
    (4.2, 7.0),
    (8.0, 10.5),
    (12.0, 15.5),
    (17.0, 20.0),
    (22.0, 26.5),
)
#: a stretch after the last line that only contains the background tone
BACKGROUND_ONLY_WINDOW = (27.2, 29.5)

NO_SPEECH_DURATION = 8.0
NO_AUDIO_DURATION = 5.0
LONG_DURATION = 12.0
LONG_SPEECH_INTERVALS: tuple = SPEECH_INTERVALS[:3]

# --- the mock pipeline these files are designed for (docs/API_CONTRACT.md) ----------------
MOCK_SPLIT_HZ = 300.0
MOCK_NOISE_DB = -30.0
MOCK_MIN_SILENCE = 0.35
MOCK_MIN_SPEECH = 0.3

SAMPLE_MP4 = "sample_30s.mp4"
SAMPLE_MOV = "sample_30s.mov"
NO_SPEECH = "no_speech.mp4"
NO_AUDIO = "no_audio.mp4"
LONG_12S = "long_12s.mp4"
NOT_A_VIDEO = "not_a_video.txt"
FAKE_MP4 = "fake.mp4"
MANIFEST = "manifest.json"


@dataclass(frozen=True)
class Samples:
    dir: Path
    sample_mp4: Path
    sample_mov: Path
    no_speech: Path
    no_audio: Path
    long_12s: Path
    not_a_video: Path
    fake_mp4: Path


@dataclass(frozen=True)
class TextSamples:
    dir: Path
    not_a_video: Path
    fake_mp4: Path


# ------------------------------------------------------------------------------------------
# audio synthesis (pure Python, sample-exact)
# ------------------------------------------------------------------------------------------
def synth_signal(duration: float, intervals: Sequence, background: bool = True) -> array.array:
    """Float samples in [-1, 1] (mono) of background tone + speech tone in `intervals`."""
    n = int(round(duration * SAMPLE_RATE))
    wb = 2.0 * math.pi * BACKGROUND_HZ / SAMPLE_RATE
    ws = 2.0 * math.pi * SPEECH_HZ / SAMPLE_RATE
    if background:
        x = array.array("d", (BACKGROUND_AMPLITUDE * math.sin(wb * i) for i in range(n)))
    else:
        x = array.array("d", bytes(8 * n))
    for start, end in intervals:
        s0 = max(0, int(round(start * SAMPLE_RATE)))
        s1 = min(n, int(round(end * SAMPLE_RATE)))
        # interval edges are multiples of 0.1 s = whole 1000 Hz periods: starts/ends at a zero crossing
        for i in range(s0, s1):
            x[i] += SPEECH_AMPLITUDE * math.sin(ws * i)
    return x


def write_wav(path: Path, signal: array.array, channels: int = 2) -> None:
    mono = array.array("h", (int(round(max(-1.0, min(1.0, v)) * 32767)) for v in signal))
    if channels == 1:
        pcm = mono
    else:
        pcm = array.array("h", bytes(2 * channels * len(mono)))
        for c in range(channels):
            pcm[c::channels] = mono
    if sys.byteorder == "big":
        pcm.byteswap()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm.tobytes())


# ------------------------------------------------------------------------------------------
# FFmpeg-equivalent filters, for --simulate (RBJ biquads exactly as FFmpeg's highpass/lowpass
# with their defaults: 2 poles, width_type=q, width=0.707)
# ------------------------------------------------------------------------------------------
def biquad(x: Sequence[float], kind: str, f0: float, q: float = 0.707,
           sr: int = SAMPLE_RATE) -> array.array:
    w0 = 2.0 * math.pi * f0 / sr
    cw, alpha = math.cos(w0), math.sin(w0) / (2.0 * q)
    if kind == "highpass":
        b0, b1, b2 = (1 + cw) / 2, -(1 + cw), (1 + cw) / 2
    elif kind == "lowpass":
        b0, b1, b2 = (1 - cw) / 2, 1 - cw, (1 - cw) / 2
    else:
        raise ValueError(kind)
    a0, a1, a2 = 1 + alpha, -2 * cw, 1 - alpha
    b0, b1, b2, a1, a2 = b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0
    y = array.array("d", bytes(8 * len(x)))
    x1 = x2 = y1 = y2 = 0.0
    for i, v in enumerate(x):
        out = b0 * v + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, v, y1, out
        y[i] = out
    return y


def one_pole_highpass_gain(f: float, fc: float) -> float:
    r = f / fc
    return r / math.sqrt(1 + r * r)


def simulate_silencedetect(x: Sequence[float], noise_db: float = MOCK_NOISE_DB,
                           min_silence: float = MOCK_MIN_SILENCE, sr: int = SAMPLE_RATE) -> list:
    """Same rule as FFmpeg silencedetect: a run of samples with |x| < threshold lasting at least
    `min_silence` is a silence."""
    thr = 10 ** (noise_db / 20)
    min_n = int(round(min_silence * sr))
    silences, run_start, count = [], 0, 0
    for i, v in enumerate(x):
        if abs(v) < thr:
            if count == 0:
                run_start = i
            count += 1
        else:
            if count >= min_n:
                silences.append((run_start / sr, i / sr))
            count = 0
    if count >= min_n:
        silences.append((run_start / sr, None))
    return silences


def db(v: float) -> float:
    return 20 * math.log10(v) if v > 0 else float("-inf")


def rms_db(x: Sequence[float]) -> float:
    if not len(x):
        return float("-inf")
    return 10 * math.log10(max(1e-20, sum(v * v for v in x) / len(x)))


def simulate(verbose: bool = True) -> dict:
    """Run the mock separation + mock speech-to-text on the synthesised (pre-AAC) audio."""
    sr = SAMPLE_RATE
    x = synth_signal(SAMPLE_DURATION, SPEECH_INTERVALS)
    voice = biquad(x, "highpass", MOCK_SPLIT_HZ)
    background = biquad(x, "lowpass", MOCK_SPLIT_HZ)
    settle = int(0.2 * sr)

    def window(sig, a, b):
        return sig[int(a * sr):int(b * sr)]

    gap_peaks = []
    edges = [0.0] + [v for iv in SPEECH_INTERVALS for v in iv] + [SAMPLE_DURATION]
    for a, b in zip(edges[0::2], edges[1::2]):
        w = window(voice, a + 0.05, b - 0.05)
        if a == 0.0:
            w = w[settle:]
        gap_peaks.append(max(abs(v) for v in w))
    speech_peak = max(abs(v) for v in window(voice, SPEECH_INTERVALS[0][0] + 0.1, SPEECH_INTERVALS[0][1] - 0.1))
    segments = media_tools.segments_from_silences(
        simulate_silencedetect(voice), SAMPLE_DURATION, MOCK_MIN_SPEECH)
    bg_only = window(background, *BACKGROUND_ONLY_WINDOW)
    no_speech_voice = biquad(synth_signal(NO_SPEECH_DURATION, ()), "highpass", MOCK_SPLIT_HZ)
    no_speech_segments = media_tools.segments_from_silences(
        simulate_silencedetect(no_speech_voice), NO_SPEECH_DURATION, MOCK_MIN_SPEECH)

    gap_peak_db = db(max(gap_peaks))
    report = {
        "background_peak_dbfs": round(db(BACKGROUND_AMPLITUDE), 2),
        "background_rms_dbfs": round(db(BACKGROUND_AMPLITUDE / math.sqrt(2)), 2),
        "voice_stem_gap_peak_dbfs": round(gap_peak_db, 2),
        "voice_stem_speech_peak_dbfs": round(db(speech_peak), 2),
        "mock_threshold_db": MOCK_NOISE_DB,
        "margin_below_threshold_db": round(MOCK_NOISE_DB - gap_peak_db, 2),
        "margin_with_1_pole_highpass_db": round(
            MOCK_NOISE_DB - db(BACKGROUND_AMPLITUDE * one_pole_highpass_gain(BACKGROUND_HZ, MOCK_SPLIT_HZ)), 2),
        "background_stem_rms_dbfs_in_gap": round(rms_db(bg_only), 2),
        "simulated_segments": segments,
        "expected_segments": [list(iv) for iv in SPEECH_INTERVALS],
        "segments_match": len(segments) == len(SPEECH_INTERVALS) and all(
            abs(a - s) < 0.01 and abs(b - e) < 0.01 for (a, b), (s, e) in zip(segments, SPEECH_INTERVALS)),
        "no_speech_segments": no_speech_segments,
    }
    if verbose:
        print(json.dumps(report, indent=2))
    return report


# ------------------------------------------------------------------------------------------
# encoding with FFmpeg
# ------------------------------------------------------------------------------------------
_H264_PREFERENCE = ("libx264", "libopenh264", "h264_mf", "h264_videotoolbox",
                    "h264_qsv", "h264_amf", "h264_nvenc")
_encoder_cache: Optional[list] = None


def _video_encoders() -> list:
    """H.264 encoders this FFmpeg build lists, best first, then mpeg4 as a last resort."""
    global _encoder_cache
    if _encoder_cache is None:
        out = media_tools.run_ffmpeg(["-encoders"]).stdout
        names = set(re.findall(r"^\s*V[A-Z.]{5}\s+(\S+)", out, re.M))
        _encoder_cache = [e for e in _H264_PREFERENCE if e in names] + ["mpeg4"]
    return _encoder_cache


def _video_args(encoder: str) -> list:
    args = ["-c:v", encoder]
    if encoder == "libx264":
        args += ["-preset", "veryfast", "-profile:v", "high"]
    args += ["-b:v", VIDEO_BITRATE, "-maxrate", "3M", "-bufsize", "4M", "-g", str(FPS),
             "-pix_fmt", "yuv420p"]
    return args


def _encode(out: Path, duration: float, wav: Optional[Path]) -> None:
    tmp = out.with_name(out.stem + ".partial" + out.suffix)
    base = ["-y", "-f", "lavfi", "-i",
            f"testsrc2=size={WIDTH}x{HEIGHT}:rate={FPS}:duration={duration:g}"]
    if wav is not None:
        base += ["-i", str(wav)]
    base += ["-map", "0:v:0"]
    if wav is not None:
        base += ["-map", "1:a:0", "-c:a", "aac", "-b:a", "192k", "-ar", str(SAMPLE_RATE), "-ac", "2"]
    else:
        base += ["-an"]
    last_error: Optional[Exception] = None
    for encoder in _video_encoders():
        try:
            media_tools.run_ffmpeg(base + _video_args(encoder) + [
                "-t", f"{duration:g}", "-movflags", "+faststart", str(tmp)])
        except media_tools.FFmpegError as exc:  # e.g. a listed hardware encoder without hardware
            last_error = exc
            continue
        if encoder == "mpeg4":
            print(f"warning: no H.264 encoder in this FFmpeg build, {out.name} uses MPEG-4 Part 2",
                  file=sys.stderr)
        os.replace(tmp, out)
        return
    raise RuntimeError(f"could not encode {out.name}: {last_error}")


def _wav(out_dir: Path, name: str, duration: float, intervals: Sequence) -> Path:
    path = out_dir / name
    write_wav(path, synth_signal(duration, intervals))
    return path


def make_sample_30s(out_dir: Path) -> Path:
    wav = _wav(out_dir, "_sample_30s.wav", SAMPLE_DURATION, SPEECH_INTERVALS)
    try:
        _encode(out_dir / SAMPLE_MP4, SAMPLE_DURATION, wav)
    finally:
        wav.unlink(missing_ok=True)
    return out_dir / SAMPLE_MP4


def make_sample_mov(out_dir: Path) -> Path:
    src = out_dir / SAMPLE_MP4
    out = out_dir / SAMPLE_MOV
    tmp = out.with_name(out.stem + ".partial.mov")
    media_tools.run_ffmpeg(["-y", "-i", str(src), "-map", "0", "-c", "copy",
                            "-movflags", "+faststart", "-f", "mov", str(tmp)])
    os.replace(tmp, out)
    return out


def make_no_speech(out_dir: Path) -> Path:
    wav = _wav(out_dir, "_no_speech.wav", NO_SPEECH_DURATION, ())
    try:
        _encode(out_dir / NO_SPEECH, NO_SPEECH_DURATION, wav)
    finally:
        wav.unlink(missing_ok=True)
    return out_dir / NO_SPEECH


def make_no_audio(out_dir: Path) -> Path:
    _encode(out_dir / NO_AUDIO, NO_AUDIO_DURATION, None)
    return out_dir / NO_AUDIO


def make_long_12s(out_dir: Path) -> Path:
    wav = _wav(out_dir, "_long_12s.wav", LONG_DURATION, LONG_SPEECH_INTERVALS)
    try:
        _encode(out_dir / LONG_12S, LONG_DURATION, wav)
    finally:
        wav.unlink(missing_ok=True)
    return out_dir / LONG_12S


def ensure_text_samples(out_dir: Path = DEFAULT_OUT_DIR) -> TextSamples:
    """The two non-video files; needs no FFmpeg."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    txt = out_dir / NOT_A_VIDEO
    fake = out_dir / FAKE_MP4
    if not txt.exists():
        txt.write_text("This is a plain text file, not a video.\n", encoding="utf-8")
    if not fake.exists():
        fake.write_text("Not really an MP4: this is plain text with a video file name.\n" * 50,
                        encoding="utf-8")
    return TextSamples(out_dir, txt, fake)


# ------------------------------------------------------------------------------------------
# verification with the real FFmpeg filters
# ------------------------------------------------------------------------------------------
def check_speech_file(path: Path, intervals: Sequence, tolerance: float = 0.06) -> list:
    """Problems (empty list = fine) when the mock STT rule would not find exactly `intervals`."""
    segments = media_tools.detect_speech_segments(
        path, MOCK_NOISE_DB, MOCK_MIN_SILENCE, MOCK_MIN_SPEECH, MOCK_SPLIT_HZ)
    if len(segments) != len(intervals):
        return [f"{path.name}: mock STT would find {len(segments)} lines {segments}, "
                f"expected {len(intervals)} {list(intervals)}"]
    problems = []
    for (a, b), (s, e) in zip(segments, intervals):
        if abs(a - s) > tolerance or abs(b - e) > tolerance:
            problems.append(f"{path.name}: line ({a:.3f}, {b:.3f}) differs from ({s}, {e}) "
                            f"by more than {tolerance} s")
    return problems


def verify_samples(samples: Samples) -> list:
    problems = []
    problems += check_speech_file(samples.sample_mp4, SPEECH_INTERVALS)
    problems += check_speech_file(samples.sample_mov, SPEECH_INTERVALS)
    problems += check_speech_file(samples.long_12s, LONG_SPEECH_INTERVALS)
    problems += check_speech_file(samples.no_speech, ())
    for path, duration in ((samples.sample_mp4, SAMPLE_DURATION), (samples.sample_mov, SAMPLE_DURATION),
                           (samples.no_speech, NO_SPEECH_DURATION), (samples.long_12s, LONG_DURATION),
                           (samples.no_audio, NO_AUDIO_DURATION)):
        info = media_tools.probe(path)
        if (info.width, info.height) != (WIDTH, HEIGHT) or abs(info.fps - FPS) > 0.01:
            problems.append(f"{path.name}: {info.width}x{info.height} @ {info.fps} fps")
        if abs(info.duration - duration) > 0.1:
            problems.append(f"{path.name}: duration {info.duration} s, expected {duration}")
        if path == samples.no_audio:
            if info.has_audio:
                problems.append(f"{path.name}: must not have an audio stream")
        elif not info.has_audio or info.audio_streams[0].codec_name != "aac":
            problems.append(f"{path.name}: expected one AAC audio stream")
    return problems


# ------------------------------------------------------------------------------------------
def _manifest_ok(out_dir: Path) -> bool:
    try:
        data = json.loads((out_dir / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return data.get("version") == FIXTURE_VERSION


def ensure_samples(out_dir: Path = DEFAULT_OUT_DIR, force: bool = False,
                   verify: bool = True, log=print) -> Samples:
    """Generate whatever is missing (or everything with force / a new FIXTURE_VERSION)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if not media_tools.have_ffmpeg():
        raise FileNotFoundError(media_tools.FFMPEG_MISSING_REASON)
    if not _manifest_ok(out_dir):
        force = True
    text = ensure_text_samples(out_dir)
    steps = [
        (SAMPLE_MP4, make_sample_30s),
        (SAMPLE_MOV, make_sample_mov),  # after the mp4 it remuxes
        (NO_SPEECH, make_no_speech),
        (NO_AUDIO, make_no_audio),
        (LONG_12S, make_long_12s),
    ]
    made = []
    for name, maker in steps:
        if force or not (out_dir / name).exists():
            log(f"generating {out_dir / name}")
            maker(out_dir)
            made.append(name)
    samples = Samples(
        dir=out_dir,
        sample_mp4=out_dir / SAMPLE_MP4,
        sample_mov=out_dir / SAMPLE_MOV,
        no_speech=out_dir / NO_SPEECH,
        no_audio=out_dir / NO_AUDIO,
        long_12s=out_dir / LONG_12S,
        not_a_video=text.not_a_video,
        fake_mp4=text.fake_mp4,
    )
    if made and verify:
        problems = verify_samples(samples)
        if problems:
            raise RuntimeError("generated media do not match the mock-mode assumptions:\n  "
                               + "\n  ".join(problems))
    if made or force:
        (out_dir / MANIFEST).write_text(json.dumps({
            "version": FIXTURE_VERSION,
            "speech_intervals": [list(iv) for iv in SPEECH_INTERVALS],
            "long_speech_intervals": [list(iv) for iv in LONG_SPEECH_INTERVALS],
            "background": {"hz": BACKGROUND_HZ, "peak": BACKGROUND_AMPLITUDE},
            "speech": {"hz": SPEECH_HZ, "peak": SPEECH_AMPLITUDE},
            "video": {"width": WIDTH, "height": HEIGHT, "fps": FPS, "encoder": (_encoder_cache or ["?"])[0]},
        }, indent=2), encoding="utf-8")
    return samples


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the end-to-end test media.")
    parser.add_argument("out_dir", nargs="?", default=str(DEFAULT_OUT_DIR),
                        help=f"output folder (default: {DEFAULT_OUT_DIR})")
    parser.add_argument("--force", action="store_true", help="regenerate even if the files exist")
    parser.add_argument("--simulate", action="store_true",
                        help="print the level analysis of the mock band split (no FFmpeg needed)")
    args = parser.parse_args(argv)
    if args.simulate:
        report = simulate()
        return 0 if report["segments_match"] and not report["no_speech_segments"] else 1
    try:
        samples = ensure_samples(Path(args.out_dir), force=args.force)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (RuntimeError, media_tools.FFmpegError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for name in (SAMPLE_MP4, SAMPLE_MOV, NO_SPEECH, NO_AUDIO, LONG_12S, NOT_A_VIDEO, FAKE_MP4):
        path = samples.dir / name
        print(f"{path}  ({path.stat().st_size / 1e6:.2f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
