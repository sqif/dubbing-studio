"""FFmpeg / ffprobe helpers (called through subprocess, never through a shell)."""
from __future__ import annotations

import json
import logging
import math
import re
import shutil
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Iterator, Sequence

from .config import get_settings
from .errors import DubbingError

log = logging.getLogger(__name__)

SAMPLE_RATE = 48000
VIDEO_CRF = "18"
VIDEO_PRESET = "veryfast"


# --- binaries -----------------------------------------------------------------------------
def _binary(kind: str) -> str:
    settings = get_settings()
    configured = settings.ffmpeg_path if kind == "ffmpeg" else settings.ffprobe_path
    found = shutil.which(configured)
    if found is None:
        var = "FFMPEG_PATH" if kind == "ffmpeg" else "FFPROBE_PATH"
        raise DubbingError(
            "INTERNAL_ERROR",
            f"{kind} was not found. Install FFmpeg (https://ffmpeg.org/download.html) and make sure "
            f"'{kind}' is on PATH, or set {var} in backend/.env.",
        )
    return found


def ffmpeg_available() -> bool:
    try:
        _binary("ffmpeg")
        _binary("ffprobe")
        return True
    except DubbingError:
        return False


def require_ffmpeg() -> None:
    _binary("ffmpeg")
    _binary("ffprobe")


def _tail(text: str, lines: int = 3) -> str:
    rows = [r.strip() for r in (text or "").strip().splitlines() if r.strip()]
    return " | ".join(rows[-lines:])[:400]


def run_ffmpeg(args: Sequence[str], *, what: str = "FFmpeg", cwd: Path | None = None,
               timeout: float | None = None) -> str:
    """Run ffmpeg with ``args``; return stderr (its log). Raise INTERNAL_ERROR on failure."""
    cmd = [_binary("ffmpeg"), "-hide_banner", "-nostdin", "-y", *[str(a) for a in args]]
    log.debug("ffmpeg: %s", " ".join(cmd))
    try:
        proc = subprocess.run(cmd, capture_output=True, cwd=str(cwd) if cwd else None,
                              timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise DubbingError("INTERNAL_ERROR", f"{what} took too long and was stopped.") from exc
    stderr = proc.stderr.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        log.error("%s failed (exit %s): %s\n%s", what, proc.returncode, " ".join(cmd), stderr)
        raise DubbingError("INTERNAL_ERROR", f"{what} failed: {_tail(stderr)}")
    return stderr


# --- probing ------------------------------------------------------------------------------
@dataclass
class ProbeInfo:
    has_video: bool
    has_audio: bool
    width: int
    height: int
    fps: float
    fps_str: str
    duration: float
    video_codec: str | None
    rotation: int = 0


def _parse_rate(value: str | None) -> Fraction | None:
    if not value or value in ("0/0", "0"):
        return None
    try:
        rate = Fraction(value)
    except (ValueError, ZeroDivisionError):
        return None
    return rate if rate > 0 else None


def choose_fps(r_frame_rate: str | None, avg_frame_rate: str | None) -> Fraction:
    """Frame rate from ``r_frame_rate``, falling back to ``avg_frame_rate`` when it is unusable
    (missing, above 240, or far above the average as with some variable-frame-rate phones)."""
    r = _parse_rate(r_frame_rate)
    avg = _parse_rate(avg_frame_rate)
    if r is not None and r <= 240 and not (avg is not None and r > avg * Fraction(3, 2)):
        return r.limit_denominator(1001)
    if avg is not None and avg <= 240:
        return avg.limit_denominator(1001)
    return Fraction(25, 1)


def fraction_str(rate: Fraction) -> str:
    return f"{rate.numerator}/{rate.denominator}"


def _rotation(stream: dict) -> int:
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            try:
                return int(round(float(side["rotation"])))
            except (TypeError, ValueError):
                pass
    try:
        return int((stream.get("tags") or {}).get("rotate", 0))
    except (TypeError, ValueError):
        return 0


def probe(path: Path) -> ProbeInfo:
    cmd = [_binary("ffprobe"), "-v", "error", "-print_format", "json", "-show_format",
           "-show_streams", str(path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=120)
    except subprocess.TimeoutExpired as exc:
        raise DubbingError("UNSUPPORTED_FILE", "This file could not be read as a video.") from exc
    if proc.returncode != 0:
        log.info("ffprobe could not read %s: %s", path, proc.stderr.decode("utf-8", "replace"))
        raise DubbingError("UNSUPPORTED_FILE",
                           "This file could not be read as a video. Upload an MP4 or MOV file.")
    try:
        data = json.loads(proc.stdout.decode("utf-8", errors="replace") or "{}")
    except json.JSONDecodeError as exc:
        raise DubbingError("UNSUPPORTED_FILE", "This file could not be read as a video.") from exc
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    video = next(
        (s for s in streams if s.get("codec_type") == "video"
         and not (s.get("disposition") or {}).get("attached_pic")),
        None,
    )
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    def _float(value) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    duration = _float(fmt.get("duration")) or _float((video or {}).get("duration")) \
        or _float((audio or {}).get("duration"))
    if video is None:
        return ProbeInfo(False, audio is not None, 0, 0, 0.0, "0/1", duration, None)
    width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    rotation = _rotation(video)
    if abs(rotation) % 180 == 90:
        width, height = height, width
    rate = choose_fps(video.get("r_frame_rate"), video.get("avg_frame_rate"))
    return ProbeInfo(
        has_video=width > 0 and height > 0,
        has_audio=audio is not None,
        width=width,
        height=height,
        fps=float(rate),
        fps_str=fraction_str(rate),
        duration=duration,
        video_codec=video.get("codec_name"),
        rotation=rotation,
    )


def media_duration(path: Path) -> float:
    cmd = [_binary("ffprobe"), "-v", "error", "-show_entries", "format=duration",
           "-of", "default=noprint_wrappers=1:nokey=1", str(path)]
    proc = subprocess.run(cmd, capture_output=True, timeout=120)
    try:
        return float(proc.stdout.decode().strip().splitlines()[0])
    except (ValueError, IndexError):
        return 0.0


def count_frames(path: Path) -> int:
    """Frame count of an MP4 written by FFmpeg (from the container's nb_frames)."""
    cmd = [_binary("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
           "stream=nb_frames", "-of", "default=noprint_wrappers=1:nokey=1", str(path)]
    proc = subprocess.run(cmd, capture_output=True, timeout=120)
    try:
        return int(proc.stdout.decode().strip().splitlines()[0])
    except (ValueError, IndexError):
        return 0


# --- audio --------------------------------------------------------------------------------
def extract_audio(src: Path, dst: Path, sample_rate: int = SAMPLE_RATE, channels: int = 2) -> Path:
    run_ffmpeg(["-i", src, "-map", "0:a:0", "-vn", "-ac", channels, "-ar", sample_rate,
                "-c:a", "pcm_s16le", dst], what="Extracting the audio")
    return dst


def convert_audio(src: Path, dst: Path, *, sample_rate: int | None = None, channels: int | None = None,
                  codec_args: Sequence[str] = ()) -> Path:
    args: list = ["-i", src, "-vn"]
    if channels:
        args += ["-ac", channels]
    if sample_rate:
        args += ["-ar", sample_rate]
    args += list(codec_args) + [dst]
    run_ffmpeg(args, what="Converting audio")
    return dst


def band_split(src: Path, voice_dst: Path, background_dst: Path, cutoff_hz: int = 300) -> None:
    """Mock separation: highpass -> voice, lowpass -> background."""
    run_ffmpeg([
        "-i", src, "-filter_complex",
        f"[0:a]asplit=2[a][b];[a]highpass=f={cutoff_hz}[v];[b]lowpass=f={cutoff_hz}[bg]",
        "-map", "[v]", "-c:a", "pcm_s16le", voice_dst,
        "-map", "[bg]", "-c:a", "pcm_s16le", background_dst,
    ], what="Splitting the audio")


def mix_files(sources: Sequence[Path], dst: Path) -> Path:
    """Sum several audio files (no level normalization)."""
    args: list = []
    for src in sources:
        args += ["-i", src]
    labels = "".join(f"[{i}:a]" for i in range(len(sources)))
    args += ["-filter_complex", f"{labels}amix=inputs={len(sources)}:normalize=0:duration=longest[m]",
             "-map", "[m]", "-c:a", "pcm_s16le", dst]
    run_ffmpeg(args, what="Mixing the background stems")
    return dst


_SILENCE_START = re.compile(r"silence_start:\s*(-?[0-9.]+(?:e-?[0-9]+)?)")
_SILENCE_END = re.compile(r"silence_end:\s*(-?[0-9.]+(?:e-?[0-9]+)?)")


def parse_silencedetect(stderr: str) -> list[tuple[float, float | None]]:
    """(start, end) of every silence in FFmpeg silencedetect output; end None = until the end."""
    silences: list[tuple[float, float | None]] = []
    pending: float | None = None
    for line in stderr.splitlines():
        m = _SILENCE_START.search(line)
        if m:
            pending = max(0.0, float(m.group(1)))
            continue
        m = _SILENCE_END.search(line)
        if m:
            end = float(m.group(1))
            silences.append((pending if pending is not None else 0.0, end))
            pending = None
    if pending is not None:
        silences.append((pending, None))
    return silences


def speech_intervals(silences: Sequence[tuple[float, float | None]], duration: float,
                     min_len: float = 0.3) -> list[tuple[float, float]]:
    """The non-silent stretches between the silences, keeping those >= ``min_len``."""
    out: list[tuple[float, float]] = []
    cursor = 0.0
    for start, end in sorted(silences, key=lambda s: s[0]):
        if start > cursor:
            out.append((cursor, min(start, duration)))
        cursor = max(cursor, duration if end is None else end)
    if cursor < duration:
        out.append((cursor, duration))
    return [(round(a, 3), round(b, 3)) for a, b in out if b - a >= min_len - 1e-9]


def silencedetect(src: Path, noise_db: float = -30.0, min_silence: float = 0.35) -> str:
    return run_ffmpeg(["-i", src, "-af", f"silencedetect=noise={noise_db}dB:d={min_silence}",
                       "-f", "null", "-"], what="Detecting silence")


def decode_audio_bytes(src: Path, sample_rate: int = SAMPLE_RATE, channels: int = 1) -> bytes:
    """Raw float32 little-endian PCM of ``src``."""
    cmd = [_binary("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-i", str(src), "-vn",
           "-ac", str(channels), "-ar", str(sample_rate), "-f", "f32le", "-acodec", "pcm_f32le", "pipe:1"]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace")
        log.error("decoding %s failed: %s", src, stderr)
        raise DubbingError("INTERNAL_ERROR", f"Decoding audio failed: {_tail(stderr)}")
    return proc.stdout


def atempo_chain(tempo: float) -> str:
    """An atempo filter chain for any tempo (each atempo stage kept within 0.5-2.0)."""
    if tempo <= 0:
        raise ValueError("tempo must be positive")
    stages = []
    remaining = tempo
    while remaining > 2.0:
        stages.append(2.0)
        remaining /= 2.0
    while remaining < 0.5:
        stages.append(0.5)
        remaining /= 0.5
    stages.append(remaining)
    return ",".join(f"atempo={s:.6f}" for s in stages)


def time_stretch(src: Path, dst: Path, tempo: float, sample_rate: int = SAMPLE_RATE) -> Path:
    run_ffmpeg(["-i", src, "-af", atempo_chain(tempo), "-ar", sample_rate, "-c:a", "pcm_s16le", dst],
               what="Changing the speech tempo")
    return dst


# --- video --------------------------------------------------------------------------------
def even(value: int) -> int:
    value = max(2, int(value))
    return value - (value % 2)


def _common_filter(fps_str: str, width: int, height: int) -> str:
    return (f"fps={fps_str},scale={even(width)}:{even(height)}:flags=bicubic,setsar=1,"
            f"format=yuv420p")


_X264 = ["-c:v", "libx264", "-preset", VIDEO_PRESET, "-crf", VIDEO_CRF, "-pix_fmt", "yuv420p"]


def make_cfr_video(src: Path, dst: Path, fps_str: str, width: int, height: int) -> Path:
    """The whole picture re-encoded once to constant frame rate (the base for exact cuts)."""
    run_ffmpeg(["-i", src, "-map", "0:v:0", "-an", "-sn", "-vf", _common_filter(fps_str, width, height),
                *_X264, dst], what="Preparing the video")
    return dst


def cut_frames(src: Path, dst: Path, start_frame: int, n_frames: int, fps_str: str,
               width: int, height: int, *, crf: str = VIDEO_CRF) -> Path:
    """Frames [start_frame, start_frame + n_frames) of a CFR video, re-encoded (exact cut)."""
    fps = Fraction(fps_str)
    args: list = []
    if start_frame > 0:
        # Half a frame early, so rounding never drops the first wanted frame.
        args += ["-ss", f"{float((start_frame - Fraction(1, 2)) / fps):.6f}"]
    args += ["-i", src, "-map", "0:v:0", "-an", "-vf", _common_filter(fps_str, width, height),
             "-frames:v", n_frames, "-c:v", "libx264", "-preset", VIDEO_PRESET, "-crf", crf,
             "-pix_fmt", "yuv420p", dst]
    run_ffmpeg(args, what="Cutting the video")
    return dst


def normalize_chunk(src: Path, dst: Path, n_frames: int, fps_str: str, width: int, height: int) -> Path:
    """Bring a lip-synced chunk back to the common format and exactly ``n_frames`` frames."""
    vf = _common_filter(fps_str, width, height) + ",tpad=stop_mode=clone:stop_duration=5"
    run_ffmpeg(["-i", src, "-map", "0:v:0", "-an", "-vf", vf, "-frames:v", n_frames, *_X264, dst],
               what="Re-encoding a lip-synced part")
    return dst


def shrink_for_upload(src: Path, dst: Path, max_bytes: int, duration: float) -> Path:
    """Re-encode ``src`` with a bitrate cap so it fits under ``max_bytes`` (API upload limits)."""
    kbps = max(300, int(max_bytes * 8 * 0.9 / max(duration, 0.1) / 1000))
    run_ffmpeg(["-i", src, "-map", "0:v:0", "-an", "-c:v", "libx264", "-preset", VIDEO_PRESET,
                "-b:v", f"{kbps}k", "-maxrate", f"{kbps}k", "-bufsize", f"{2 * kbps}k",
                "-pix_fmt", "yuv420p", dst], what="Compressing a video part for upload")
    return dst


def _concat_quote(name: str) -> str:
    return "'" + name.replace("'", "'\\''") + "'"


def concat_videos(chunks: Sequence[Path], dst: Path, list_path: Path) -> Path:
    """Join chunks of identical format without re-encoding (concat demuxer)."""
    lines = []
    for chunk in chunks:
        try:
            rel = chunk.relative_to(list_path.parent).as_posix()
        except ValueError:
            rel = chunk.as_posix()
        lines.append(f"file {_concat_quote(rel)}")
    list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", list_path, "-c", "copy", dst],
               what="Joining the video parts")
    return dst


def escape_filter_path(path: str) -> str:
    """Escape a file path for use as a filter option value, e.g. subtitles=filename=<this>.

    FFmpeg parses filter graphs at two levels: the graph (quotes) and the filter options
    (``:`` separates options, so a Windows drive colon must be ``\\:``). The value is wrapped
    in single quotes so the graph level leaves the backslashes alone. Paths containing a single
    quote are not supported (the pipeline passes a plain file name and sets the working folder).
    """
    p = str(path).replace("\\", "/")
    if "'" in p:
        raise ValueError("filter paths must not contain a single quote")
    return "'" + p.replace(":", "\\:") + "'"


def iter_gray_frames(src: Path, width: int, height: int, fps: float) -> Iterator[bytes]:
    """Gray frames of ``src`` at ``fps``, scaled to width x height, one bytes object each."""
    cmd = [_binary("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-i", str(src),
           "-map", "0:v:0", "-an", "-vf", f"fps={fps},scale={width}:{height},format=gray",
           "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1"]
    frame_size = width * height
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        assert proc.stdout is not None
        while True:
            buf = proc.stdout.read(frame_size)
            if not buf or len(buf) < frame_size:
                break
            yield buf
    finally:
        if proc.stdout:
            proc.stdout.close()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:  # pragma: no cover
            proc.kill()
        if proc.stderr:
            proc.stderr.close()


def mux_final(
    video_src: Path,
    audio_src: Path,
    dst: Path,
    *,
    copy_video: bool,
    width: int,
    height: int,
    soft_subtitles: Path | None = None,
    burn_subtitles_name: str | None = None,
    language3: str = "und",
    cwd: Path | None = None,
) -> Path:
    """Final MP4: picture + new audio (AAC 192k, 48 kHz) + optional mov_text subtitle track.

    ``burn_subtitles_name`` is a file name inside ``cwd`` that gets drawn into the picture with
    libass (shapes Arabic correctly); burning forces a re-encode.
    """
    args: list = ["-i", video_src, "-i", audio_src]
    if soft_subtitles is not None:
        args += ["-i", soft_subtitles]
    args += ["-map", "0:v:0", "-map", "1:a:0"]
    if soft_subtitles is not None:
        args += ["-map", "2:s:0"]
    filters = []
    if not copy_video or burn_subtitles_name:
        if width % 2 or height % 2:
            filters.append(f"scale={even(width)}:{even(height)}")
        if burn_subtitles_name:
            filters.append(f"subtitles=filename={escape_filter_path(burn_subtitles_name)}")
        filters.append("format=yuv420p")
        args += ["-vf", ",".join(filters), *_X264]
    else:
        args += ["-c:v", "copy"]
    args += ["-c:a", "aac", "-b:a", "192k", "-ar", SAMPLE_RATE, "-ac", 2,
             "-metadata:s:a:0", f"language={language3}"]
    if soft_subtitles is not None:
        args += ["-c:s", "mov_text", "-metadata:s:s:0", f"language={language3}",
                 "-metadata:s:s:0", "handler_name=Subtitles"]
    args += ["-movflags", "+faststart", dst]
    run_ffmpeg(args, what="Merging video, audio and subtitles", cwd=cwd)
    return dst


def generate_test_video(dst: Path, *, duration: float = 6.0, with_audio: bool = True,
                        tone_pattern: tuple[float, float] = (1.5, 1.0), size: str = "320x240",
                        rate: int = 25) -> Path:
    """A synthetic clip (testsrc2 + 1 kHz tone bursts) for tests and smoke runs."""
    on, off = tone_pattern
    period = on + off
    args: list = ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}:duration={duration}"]
    if with_audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=1000:sample_rate=48000:duration={duration}",
                 "-af", f"volume='if(lt(mod(t,{period}),{on}),0.6,0)':eval=frame"]
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if with_audio:
        args += ["-c:a", "aac", "-shortest"]
    args += [dst]
    run_ffmpeg(args, what="Generating a test video")
    return dst


def seconds_to_frames(seconds: float, fps: float) -> int:
    return int(math.floor(seconds * fps + 1e-6))
