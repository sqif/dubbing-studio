"""Where faces are visible, and which parts of the video get lip-synced.

Detection runs OpenCV Haar cascades (frontal + profile, both directions) on frames sampled at
~4 fps; a frame "has a face" if a face box is at least 6 % of the frame height. Face frames are
merged into spans (gaps <= 0.5 s), padded by 0.2 s, and spans shorter than 1 s are dropped.
Everything except ``detect_faces`` is pure and unit-tested.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence

SAMPLE_FPS = 4.0
MIN_FACE_HEIGHT_FRAC = 0.06
MAX_GAP_SEC = 0.5
PAD_SEC = 0.2
MIN_SPAN_SEC = 1.0
MIN_CONSECUTIVE = 2          # a face must be seen in at least 2 samples in a row
SPEECH_JOIN_GAP_SEC = 1.0
MIN_WARNING_SEC = 0.5


@dataclass(frozen=True, order=True)
class Span:
    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


def _as_spans(intervals: Iterable) -> list[Span]:
    out = []
    for item in intervals:
        if isinstance(item, Span):
            out.append(item)
        else:
            a, b = item
            out.append(Span(float(a), float(b)))
    return sorted(s for s in out if s.end > s.start)


def merge_spans(spans: Iterable, max_gap: float = 0.0) -> list[Span]:
    merged: list[Span] = []
    for span in _as_spans(spans):
        if merged and span.start - merged[-1].end <= max_gap:
            merged[-1] = Span(merged[-1].start, max(merged[-1].end, span.end))
        else:
            merged.append(span)
    return merged


def consecutive_only(flags: Sequence[bool], min_run: int = MIN_CONSECUTIVE) -> list[bool]:
    """Keep a detection only if it is part of a run of at least ``min_run`` samples in a row
    (a single-frame hit is usually a false positive on texture or patterns)."""
    out = [False] * len(flags)
    i = 0
    while i < len(flags):
        if not flags[i]:
            i += 1
            continue
        j = i
        while j < len(flags) and flags[j]:
            j += 1
        if j - i >= min_run:
            out[i:j] = [True] * (j - i)
        i = j
    return out


def detections_to_spans(
    sample_times: Sequence[float],
    has_face: Sequence[bool],
    sample_interval: float = 1.0 / SAMPLE_FPS,
    *,
    max_gap: float = MAX_GAP_SEC,
    pad: float = PAD_SEC,
    min_len: float = MIN_SPAN_SEC,
    min_run: int = MIN_CONSECUTIVE,
    duration: float | None = None,
) -> list[Span]:
    """Per-sample face flags -> face spans: ignore runs shorter than ``min_run`` samples, merge
    gaps <= max_gap, pad, and drop spans shorter than ``min_len``."""
    flags = consecutive_only(list(has_face), min_run)
    raw = [Span(t, t + sample_interval) for t, flag in zip(sample_times, flags) if flag]
    spans = merge_spans(raw, max_gap=max_gap + 1e-9)
    end_limit = duration if duration is not None else math.inf
    padded = [Span(max(0.0, s.start - pad), min(end_limit, s.end + pad)) for s in spans]
    return [s for s in merge_spans(padded) if s.duration >= min_len - 1e-9]


def _overlap(a: Span, b: Span) -> float:
    return max(0.0, min(a.end, b.end) - max(a.start, b.start))


def spans_overlapping(spans: Iterable, intervals: Iterable) -> list[Span]:
    """The spans that overlap at least one of ``intervals`` (e.g. face spans x dubbed lines)."""
    targets = _as_spans(intervals)
    return [s for s in _as_spans(spans) if any(_overlap(s, t) > 0 for t in targets)]


def subtract_spans(intervals: Iterable, spans: Iterable) -> list[Span]:
    """Parts of ``intervals`` not covered by ``spans``."""
    holes = merge_spans(spans)
    out: list[Span] = []
    for iv in _as_spans(intervals):
        pieces = [iv]
        for hole in holes:
            next_pieces = []
            for p in pieces:
                if _overlap(p, hole) <= 0:
                    next_pieces.append(p)
                    continue
                if hole.start > p.start:
                    next_pieces.append(Span(p.start, hole.start))
                if hole.end < p.end:
                    next_pieces.append(Span(hole.end, p.end))
            pieces = next_pieces
        out.extend(p for p in pieces if p.duration > 0)
    return sorted(out)


def speech_regions(lines: Iterable, join_gap: float = SPEECH_JOIN_GAP_SEC) -> list[Span]:
    """Dubbed speech as continuous regions (lines closer than ``join_gap`` are joined)."""
    return merge_spans(lines, max_gap=join_gap)


def no_face_stretches(
    lines: Iterable, lipsync_spans: Iterable, *, join_gap: float = SPEECH_JOIN_GAP_SEC,
    min_len: float = MIN_WARNING_SEC,
) -> list[Span]:
    """Stretches of dubbed speech that are not lip-synced (no face visible)."""
    line_spans = _as_spans(lines)
    gaps = subtract_spans(speech_regions(line_spans, join_gap), lipsync_spans)
    # Only report stretches that actually contain speech (not just the joined silence).
    with_speech = [g for g in gaps if any(_overlap(g, ln) > 0 for ln in line_spans)]
    trimmed = []
    for g in with_speech:
        inside = [Span(max(g.start, ln.start), min(g.end, ln.end)) for ln in line_spans
                  if _overlap(g, ln) > 0]
        span = Span(min(s.start for s in inside), max(s.end for s in inside))
        if span.duration >= min_len:
            trimmed.append(span)
    return trimmed


def no_face_warning(span: Span) -> str:
    return f"No face visible from {span.start:.1f} s to {span.end:.1f} s; audio replaced only there."


NO_FACES_WARNING = (
    "No face was found in the video, so lip-sync was skipped and only the audio was replaced."
)


def coverage(lines: Iterable, spans: Iterable) -> float:
    """Share of dubbed speech time that is inside lip-synced spans (0-1)."""
    line_spans = merge_spans(lines)
    total = sum(s.duration for s in line_spans)
    if total <= 0:
        return 0.0
    covered_spans = merge_spans(spans)
    covered = sum(_overlap(a, b) for a in line_spans for b in covered_spans)
    return max(0.0, min(1.0, covered / total))


def split_long_spans(
    spans: Iterable, lines: Iterable, max_len: float = 60.0, min_len: float = MIN_SPAN_SEC
) -> list[Span]:
    """Split spans longer than ``max_len`` so each lip-sync request stays manageable.

    Cuts go in the middle of a pause between dubbed lines when possible.
    """
    line_spans = merge_spans(lines)
    out: list[Span] = []
    for span in _as_spans(spans):
        start = span.start
        while span.end - start > max_len:
            candidates = []
            inside = [ln for ln in line_spans if ln.end > start and ln.start < span.end]
            for a, b in zip(inside, inside[1:]):
                mid = (a.end + b.start) / 2.0
                if start + min_len <= mid <= start + max_len and span.end - mid >= min_len:
                    candidates.append(mid)
            cut = max(candidates) if candidates else start + max_len
            if span.end - cut < min_len:
                cut = span.end - min_len
            out.append(Span(start, cut))
            start = cut
        out.append(Span(start, span.end))
    return out


def plan_chunks(
    spans: Iterable, fps: float, total_frames: int, min_frames: int = 2
) -> list[tuple[int, int, bool]]:
    """Frame ranges [a, b) covering the whole video; ``True`` marks the ones to lip-sync."""
    ranges: list[list[int]] = []
    for span in _as_spans(spans):
        a = max(0, int(math.floor(span.start * fps + 1e-6)))
        b = min(total_frames, int(math.ceil(span.end * fps - 1e-6)))
        if ranges:
            prev = ranges[-1]
            if a < prev[1]:
                a = prev[1]
            elif a - prev[1] < min_frames:
                a = prev[1]  # absorb a tiny gap into this chunk
        elif a < min_frames:
            a = 0
        if b - a < min_frames:
            continue
        ranges.append([a, b])
    if ranges and total_frames - ranges[-1][1] < min_frames:
        ranges[-1][1] = total_frames
    chunks: list[tuple[int, int, bool]] = []
    cursor = 0
    for a, b in ranges:
        if a > cursor:
            chunks.append((cursor, a, False))
        chunks.append((a, b, True))
        cursor = b
    if cursor < total_frames:
        chunks.append((cursor, total_frames, False))
    return chunks


# --- detection (OpenCV) -------------------------------------------------------------------
class FaceDetectionUnavailable(Exception):
    """OpenCV or its Haar cascades can't be used here; the pipeline skips lip-sync."""


def _load_cascades():
    try:
        import cv2  # type: ignore

        base = getattr(getattr(cv2, "data", None), "haarcascades", "")
        frontal = cv2.CascadeClassifier(os.path.join(base, "haarcascade_frontalface_default.xml"))
        profile = cv2.CascadeClassifier(os.path.join(base, "haarcascade_profileface.xml"))
    except Exception as exc:  # ImportError, or AttributeError on OpenCV 5 (no CascadeClassifier)
        raise FaceDetectionUnavailable(
            f"OpenCV face detection is not available ({type(exc).__name__}: {exc}); "
            "install opencv-python-headless>=4.10,<5"
        ) from exc
    if frontal.empty():
        raise FaceDetectionUnavailable("OpenCV's face detection model could not be loaded")
    return cv2, frontal, (None if profile.empty() else profile)


def frame_has_face(gray, cv2, frontal, profile, min_height_frac: float = MIN_FACE_HEIGHT_FRAC) -> bool:
    height = gray.shape[0]
    min_px = max(12, int(round(height * min_height_frac)))
    # scaleFactor 1.2 is ~3.5x faster than 1.1 at 360 px (0.08 s vs 0.28 s per frame on 4 cores),
    # so a 5-minute video takes ~1.5 min to scan; faces in talking-head video are large anyway.
    params = {"scaleFactor": 1.2, "minNeighbors": 5, "minSize": (min_px, min_px)}
    if len(frontal.detectMultiScale(gray, **params)) > 0:
        return True
    if profile is not None:
        if len(profile.detectMultiScale(gray, **params)) > 0:
            return True
        if len(profile.detectMultiScale(cv2.flip(gray, 1), **params)) > 0:
            return True
    return False


def detect_faces(
    video_path: Path,
    width: int,
    height: int,
    duration: float,
    *,
    sample_fps: float = SAMPLE_FPS,
    progress: Callable[[float], None] | None = None,
) -> tuple[list[float], list[bool]]:
    """Sample frames with FFmpeg (gray, <= 360 px high) and run the cascades on each."""
    from . import media

    cv2, frontal, profile = _load_cascades()
    import numpy as np

    out_h = min(360, max(2, int(height)))
    out_h -= out_h % 2
    out_w = max(2, int(round(width * out_h / max(1, height))))
    out_w -= out_w % 2
    expected = max(1, int(duration * sample_fps))
    times: list[float] = []
    flags: list[bool] = []
    for i, buf in enumerate(media.iter_gray_frames(video_path, out_w, out_h, sample_fps)):
        gray = np.frombuffer(buf, dtype=np.uint8).reshape(out_h, out_w)
        gray = cv2.equalizeHist(gray)
        times.append(i / sample_fps)
        flags.append(frame_has_face(gray, cv2, frontal, profile))
        if progress is not None and i % 8 == 0:
            progress(min(1.0, (i + 1) / expected))
    if progress is not None:
        progress(1.0)
    return times, flags
