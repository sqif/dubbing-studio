"""Small FFmpeg / ffprobe helpers shared by the sample generator, the API tests and the
five-language sample-run script. Standard library only.

The binaries are looked up the same way the backend does it: `FFMPEG_PATH` / `FFPROBE_PATH`
if set, otherwise `ffmpeg` / `ffprobe` on PATH.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

FFMPEG_MISSING_REASON = (
    "FFmpeg not found: `ffmpeg` and `ffprobe` must be on PATH "
    "(or set FFMPEG_PATH / FFPROBE_PATH to the executables)"
)


class FFmpegError(RuntimeError):
    def __init__(self, cmd: Sequence[str], returncode: int, stderr: str) -> None:
        tail = "\n".join(stderr.strip().splitlines()[-25:])
        super().__init__(f"command failed (exit {returncode}): {' '.join(cmd)}\n{tail}")
        self.cmd = list(cmd)
        self.returncode = returncode
        self.stderr = stderr


def _find(env_var: str, default: str) -> Optional[str]:
    name = os.environ.get(env_var) or default
    found = shutil.which(name)
    if found:
        return found
    if os.path.isfile(name):
        return name
    return None


def ffmpeg_bin() -> Optional[str]:
    return _find("FFMPEG_PATH", "ffmpeg")


def ffprobe_bin() -> Optional[str]:
    return _find("FFPROBE_PATH", "ffprobe")


def have_ffmpeg() -> bool:
    return ffmpeg_bin() is not None and ffprobe_bin() is not None


def _run(cmd: Sequence[str], timeout: float) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        list(cmd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise FFmpegError(cmd, proc.returncode, proc.stderr)
    return proc


def run_ffmpeg(args: Sequence[str], timeout: float = 600.0) -> subprocess.CompletedProcess:
    exe = ffmpeg_bin()
    if not exe:
        raise FileNotFoundError(FFMPEG_MISSING_REASON)
    return _run([exe, "-hide_banner", "-nostdin", *[str(a) for a in args]], timeout)


def ffprobe_json(path: Path | str, timeout: float = 120.0) -> dict:
    exe = ffprobe_bin()
    if not exe:
        raise FileNotFoundError(FFMPEG_MISSING_REASON)
    proc = _run(
        [exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        timeout,
    )
    return json.loads(proc.stdout or "{}")


def parse_rate(value: Any) -> float:
    """'30/1' -> 30.0, '30000/1001' -> 29.97, '0/0' -> 0.0."""
    if value is None:
        return 0.0
    text = str(value)
    if "/" in text:
        num, den = text.split("/", 1)
        try:
            n, d = float(num), float(den)
        except ValueError:
            return 0.0
        return n / d if d else 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


@dataclass
class StreamInfo:
    index: int
    codec_type: str
    codec_name: str
    language: Optional[str]
    raw: dict = field(repr=False, default_factory=dict)


@dataclass
class MediaInfo:
    path: Path
    duration: float
    width: Optional[int]
    height: Optional[int]
    fps: float  # r_frame_rate of the first video stream
    avg_fps: float
    video_codec: Optional[str]
    audio_streams: list = field(default_factory=list)
    subtitle_streams: list = field(default_factory=list)
    raw: dict = field(repr=False, default_factory=dict)

    @property
    def has_video(self) -> bool:
        return self.video_codec is not None

    @property
    def has_audio(self) -> bool:
        return bool(self.audio_streams)


def probe(path: Path | str) -> MediaInfo:
    data = ffprobe_json(path)
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)

    def info(s: dict) -> StreamInfo:
        tags = s.get("tags") or {}
        return StreamInfo(
            index=int(s.get("index", -1)),
            codec_type=str(s.get("codec_type")),
            codec_name=str(s.get("codec_name")),
            language=tags.get("language"),
            raw=s,
        )

    duration = parse_rate(fmt.get("duration"))
    if not duration and video is not None:
        duration = parse_rate(video.get("duration"))
    return MediaInfo(
        path=Path(path),
        duration=duration,
        width=int(video["width"]) if video and video.get("width") else None,
        height=int(video["height"]) if video and video.get("height") else None,
        fps=parse_rate(video.get("r_frame_rate")) if video else 0.0,
        avg_fps=parse_rate(video.get("avg_frame_rate")) if video else 0.0,
        video_codec=video.get("codec_name") if video else None,
        audio_streams=[info(s) for s in streams if s.get("codec_type") == "audio"],
        subtitle_streams=[info(s) for s in streams if s.get("codec_type") == "subtitle"],
        raw=data,
    )


_MEAN_RE = re.compile(r"mean_volume:\s*(-?inf|-?\d+(?:\.\d+)?)\s*dB")
_MAX_RE = re.compile(r"max_volume:\s*(-?inf|-?\d+(?:\.\d+)?)\s*dB")


def _volumedetect(path: Path | str, start: Optional[float], end: Optional[float],
                  filters: Optional[str]) -> str:
    chain = []
    if start is not None or end is not None:
        parts = []
        if start is not None:
            parts.append(f"start={max(0.0, start):.3f}")
        if end is not None:
            parts.append(f"end={end:.3f}")
        chain += ["atrim=" + ":".join(parts), "asetpts=PTS-STARTPTS"]
    if filters:
        chain.append(filters)
    chain.append("volumedetect")
    proc = run_ffmpeg(["-i", str(path), "-map", "0:a:0", "-vn", "-sn", "-dn",
                       "-af", ",".join(chain), "-f", "null", "-"])
    return proc.stderr


def mean_volume(path: Path | str, start: Optional[float] = None, end: Optional[float] = None,
                filters: Optional[str] = None) -> float:
    """RMS level in dBFS (FFmpeg `volumedetect` mean_volume) of the first audio stream,
    optionally trimmed to [start, end] seconds and passed through `filters` first.
    Returns -inf when there are no samples."""
    found = _MEAN_RE.findall(_volumedetect(path, start, end, filters))
    return float(found[-1]) if found else float("-inf")


def max_volume(path: Path | str, start: Optional[float] = None, end: Optional[float] = None,
               filters: Optional[str] = None) -> float:
    """Peak level in dBFS (FFmpeg `volumedetect` max_volume)."""
    found = _MAX_RE.findall(_volumedetect(path, start, end, filters))
    return float(found[-1]) if found else float("-inf")


def segments_from_silences(silences: Iterable[tuple], duration: float,
                           min_speech: float = 0.3) -> list:
    """Turn silencedetect output [(silence_start, silence_end_or_None), ...] into the
    non-silent stretches the mock speech-to-text reports (at least `min_speech` long)."""
    segments = []
    cursor = 0.0
    for start, end in silences:
        if start - cursor >= min_speech:
            segments.append((round(cursor, 3), round(start, 3)))
        cursor = duration if end is None else max(cursor, end)
    if duration - cursor >= min_speech:
        segments.append((round(cursor, 3), round(duration, 3)))
    return segments


_SIL_START_RE = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
_SIL_END_RE = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)")


def detect_speech_segments(path: Path | str, noise_db: float = -30.0, min_silence: float = 0.35,
                           min_speech: float = 0.3, highpass_hz: Optional[float] = 300.0) -> list:
    """Re-implements the mock speech-to-text of the backend with the real FFmpeg filters:
    `highpass=f=300` (the mock "voice" stem), then `silencedetect=noise=-30dB:d=0.35`; every
    non-silent stretch of at least 0.3 s is one line."""
    chain = []
    if highpass_hz:
        chain.append(f"highpass=f={highpass_hz:g}")
    chain.append(f"silencedetect=noise={noise_db:g}dB:d={min_silence:g}")
    proc = run_ffmpeg(["-i", str(path), "-map", "0:a:0", "-vn", "-sn", "-dn",
                       "-af", ",".join(chain), "-f", "null", "-"])
    silences: list = []
    for line in proc.stderr.splitlines():
        m = _SIL_START_RE.search(line)
        if m:
            silences.append([float(m.group(1)), None])
            continue
        m = _SIL_END_RE.search(line)
        if m and silences and silences[-1][1] is None:
            silences[-1][1] = float(m.group(1))
    duration = probe(path).duration
    return segments_from_silences([(max(0.0, s), e) for s, e in silences], duration, min_speech)
