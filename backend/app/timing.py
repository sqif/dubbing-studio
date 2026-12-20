"""Fitting each dubbed line into the time slot of the original line.

Goal: every dubbed line starts at the original start time and ends within ~0.3 s of the
original end. The decision logic here is pure: the audio operations (synthesize, stretch,
trim) are passed in as callables, so the whole loop can be unit-tested with fake clips.

Per line, with d = measured duration of the (silence-trimmed) TTS clip and s = slot length:

* |d - s| <= 0.15 s                -> keep as is.
* d > s + 0.15 and d/s <= 1.25     -> speed up to exactly s (TTS-native speed if the
                                      provider supports it, fine-tuned with FFmpeg atempo).
* d/s > 1.25                       -> ask the translator for a shorter line
                                      (budget = chars * s/d * 0.95) and synthesize again,
                                      at most 2 rewrites; then speed up by at most 1.4x;
                                      then let it run into the silence before the next
                                      line; only as a last resort cut it with a 50 ms fade.
* d < s - 0.15                     -> slow down with atempo, at most to 0.85x. If the line
                                      still ends more than 0.3 s early, ask the translator
                                      for a slightly fuller line of about the slot's
                                      character budget (counts as a rewrite), synthesize
                                      again and re-apply these rules. Whatever is left of
                                      the slot stays silent.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from .languages import chars_per_second

TOLERANCE = 0.15            # seconds of slack before we change the tempo
MAX_SPEEDUP = 1.25          # speed-up allowed before rewriting the line
MAX_SPEEDUP_FINAL = 1.4     # speed-up allowed after the rewrites are used up
MIN_TEMPO = 0.85            # slowest we go when a line is too short
EXPAND_THRESHOLD = 0.3      # a line ending this much before its slot end gets expanded
MAX_REWRITES = 2
SHORTEN_SAFETY = 0.95
GUARD_SEC = 0.05            # silence always kept before the next line starts
MIN_ROOM = 0.2              # never plan a line into less than this
FADE_SEC = 0.05
NATIVE_FINE_TUNE_SEC = 0.04  # after TTS-native speed, fix the rest with atempo if off by more
TRIM_NOTICE_SEC = 0.1       # shorter trims are not reported as "cut"


def char_budget(slot_sec: float, language: str) -> int:
    """Characters that fit in ``slot_sec`` when spoken at a natural pace in ``language``."""
    return max(6, int(round(max(0.0, slot_sec) * chars_per_second(language))))


def shorten_budget(current_chars: int, slot_sec: float, duration_sec: float) -> int:
    """Target length for a rewrite of a line that came out ``duration_sec`` long."""
    if duration_sec <= 0:
        return max(3, current_chars)
    return max(3, int(math.floor(current_chars * (slot_sec / duration_sec) * SHORTEN_SAFETY)))


def room_for_line(start: float, end: float, next_start: float | None, media_end: float) -> float:
    """Longest the dubbed line may be without running into the next line or the video end.

    Normally that is up to ``GUARD_SEC`` before the next line. If the next line already
    overlaps this one in the original (cross-talk), the line keeps to its own slot.
    """
    limit = media_end
    if next_start is not None:
        if next_start >= end - 1e-6:
            limit = min(limit, next_start - GUARD_SEC)
        else:
            limit = min(limit, end)
    return max(MIN_ROOM, limit - start)


@dataclass
class FitResult:
    text: str
    clip: Any
    duration: float
    tempo: float              # natural duration / final duration (1.0 = untouched)
    natural_duration: float   # duration of the last synthesis at speed 1.0
    rewrites: int = 0
    overflow: bool = False    # runs past the slot into the following silence
    trimmed: bool = False     # had to be cut (last resort)
    steps: list[str] = field(default_factory=list)


def fit_line(
    text: str,
    slot: float,
    room: float,
    *,
    synthesize: Callable[[str, float], Any],
    duration_of: Callable[[Any], float],
    change_tempo: Callable[[Any, float], Any],
    shorten: Callable[[str, int], str],
    trim_to: Callable[[Any, float], Any],
    expand: Callable[[str, int], str] | None = None,
    language: str = "en",
    native_speed: tuple[float, float] | None = None,
) -> FitResult:
    """Synthesize ``text`` and fit it to ``slot`` seconds (never longer than ``room``).

    * ``synthesize(text, speed)`` returns a silence-trimmed clip; ``speed`` is only != 1.0
      when ``native_speed`` (the provider's supported speed range) is given.
    * ``change_tempo(clip, tempo)`` time-stretches without changing pitch (tempo > 1 = faster).
    * ``shorten(text, max_chars)`` returns a shorter rewrite of the line.
    * ``expand(text, min_chars)`` returns a slightly fuller line of about ``min_chars``
      characters (the slot's budget in ``language``); used when a line is far too short.
    * ``trim_to(clip, seconds)`` cuts the clip with a short fade-out.
    """
    room = max(MIN_ROOM, room)
    slot_eff = max(MIN_ROOM, min(slot, room))
    upper = min(slot_eff + TOLERANCE, room)
    lower = slot_eff - TOLERANCE
    steps: list[str] = []

    clip = synthesize(text, 1.0)
    d = duration_of(clip)
    natural = d
    rewrites = 0

    def apply_speed(current_clip: Any, current_text: str, tempo: float) -> Any:
        target = natural / tempo
        if native_speed is not None and tempo > 1.0 + 1e-3:
            lo, hi = native_speed
            native = max(lo, min(hi, tempo))
            steps.append(f"native speed {native:.3f}")
            new_clip = synthesize(current_text, native)
            got = duration_of(new_clip)
            if got > 0 and abs(got - target) > NATIVE_FINE_TUNE_SEC:
                residual = max(0.8, min(MAX_SPEEDUP_FINAL, got / target))
                steps.append(f"atempo {residual:.3f}")
                new_clip = change_tempo(new_clip, residual)
            return new_clip
        steps.append(f"atempo {tempo:.3f}")
        return change_tempo(current_clip, tempo)

    overflow = False
    trimmed = False
    while True:
        if d > upper:
            need = d / slot_eff
            if need <= MAX_SPEEDUP:
                clip = apply_speed(clip, text, need)
                d = duration_of(clip)
                break
            if rewrites < MAX_REWRITES:
                max_chars = shorten_budget(len(text), slot_eff, d)
                rewrites += 1
                new_text = (shorten(text, max_chars) or "").strip()
                steps.append(f"rewrite {rewrites} to <= {max_chars} chars")
                if new_text and len(new_text) < len(text):
                    text = new_text
                    clip = synthesize(text, 1.0)
                    d = duration_of(clip)
                    natural = d
                else:
                    rewrites = MAX_REWRITES  # the translator can't make it shorter
                continue
            tempo = min(need, MAX_SPEEDUP_FINAL)
            clip = apply_speed(clip, text, tempo)
            d = duration_of(clip)
            break
        if d < lower and d > 0:
            tempo = max(d / slot_eff, MIN_TEMPO)
            if tempo < 1.0 - 1e-3:
                steps.append(f"atempo {tempo:.3f}")
                clip = change_tempo(clip, tempo)
                d = duration_of(clip)
            if expand is not None and slot_eff - d > EXPAND_THRESHOLD and rewrites < MAX_REWRITES:
                min_chars = char_budget(slot_eff, language)
                rewrites += 1
                new_text = (expand(text, min_chars) or "").strip()
                steps.append(f"expand {rewrites} to ~{min_chars} chars")
                if new_text and len(new_text) > len(text):
                    text = new_text
                    clip = synthesize(text, 1.0)
                    d = duration_of(clip)
                    natural = d
                    continue
                # The expansion isn't longer: keep the slowed-down clip.
            break
        break

    tempo_applied = natural / d if d > 0 else 1.0
    if d > room + 1e-3:
        steps.append(f"trim to {room:.3f}s")
        cut = d - room
        clip = trim_to(clip, room)
        d = duration_of(clip)
        trimmed = cut > TRIM_NOTICE_SEC  # a few ms under the fade-out is inaudible: no warning
    elif d > slot_eff + TOLERANCE + 1e-6:
        overflow = True

    return FitResult(
        text=text,
        clip=clip,
        duration=d,
        tempo=round(tempo_applied, 3),
        natural_duration=natural,
        rewrites=rewrites,
        overflow=overflow,
        trimmed=trimmed,
        steps=steps,
    )


def line_timing(start: float, end: float, dub_duration: float) -> dict[str, float]:
    """Where the dubbed line sits and how far its edges are from the original line."""
    dub_start = start
    dub_end = start + max(0.0, dub_duration)
    return {
        "dub_start": round(dub_start, 3),
        "dub_end": round(dub_end, 3),
        "start_offset": round(abs(dub_start - start), 3),
        "end_offset": round(abs(dub_end - end), 3),
    }


def summarize_metrics(lines: Sequence[dict], lipsync_coverage: float) -> dict[str, float | int]:
    """Job metrics: lines, max_start_offset, max_end_offset, mean_end_offset, lipsync_coverage."""
    voiced = [line for line in lines if line.get("dub_end") is not None]
    start_offsets = [float(line["start_offset"]) for line in voiced]
    end_offsets = [float(line["end_offset"]) for line in voiced]
    return {
        "lines": len(lines),
        "max_start_offset": round(max(start_offsets), 3) if start_offsets else 0.0,
        "max_end_offset": round(max(end_offsets), 3) if end_offsets else 0.0,
        "mean_end_offset": round(sum(end_offsets) / len(end_offsets), 3) if end_offsets else 0.0,
        "lipsync_coverage": round(max(0.0, min(1.0, lipsync_coverage)), 3),
    }
