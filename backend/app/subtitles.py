"""WebVTT and SRT subtitles from the translated lines (timed to the dubbed audio)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .languages import is_rtl

RLM = "\u200f"  # RIGHT-TO-LEFT MARK
LINE_WIDTH = 42
MIN_CUE_SEC = 0.8


@dataclass
class Cue:
    start: float
    end: float
    lines: list[str]


def format_timestamp(seconds: float, fmt: str = "vtt") -> str:
    """``HH:MM:SS.mmm`` (WebVTT) or ``HH:MM:SS,mmm`` (SRT)."""
    total_ms = max(0, int(round(float(seconds) * 1000)))
    hours, rest = divmod(total_ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, ms = divmod(rest, 1000)
    sep = "," if fmt == "srt" else "."
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{sep}{ms:03d}"


def _greedy_wrap(words: list[str], width: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in words:
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def wrap_text(text: str, width: int = LINE_WIDTH) -> list[str]:
    """Wrap at ~``width`` characters; two-line cues are balanced around the middle."""
    words = text.split()
    if not words:
        return []
    single = " ".join(words)
    if len(single) <= width:
        return [single]
    lines = _greedy_wrap(words, width)
    if len(lines) == 2:
        best = None
        for i in range(1, len(words)):
            left, right = " ".join(words[:i]), " ".join(words[i:])
            if len(left) <= width and len(right) <= width:
                score = abs(len(left) - len(right))
                if best is None or score < best[0]:
                    best = (score, [left, right])
        if best is not None:
            return best[1]
    return lines


def build_cues(segments: Sequence[dict], language: str, width: int = LINE_WIDTH) -> list[Cue]:
    """One cue per voiced line, from ``dub_start`` to ``dub_end`` (at least MIN_CUE_SEC long,
    never overlapping the next cue). Arabic (and other RTL) lines are wrapped in U+200F."""
    voiced = [
        s for s in segments
        if s.get("dub_start") is not None and s.get("dub_end") is not None
        and str(s.get("translated_text") or "").strip()
    ]
    voiced.sort(key=lambda s: float(s["dub_start"]))
    rtl = is_rtl(language)
    cues: list[Cue] = []
    for i, seg in enumerate(voiced):
        start = float(seg["dub_start"])
        end = max(float(seg["dub_end"]), start + MIN_CUE_SEC)
        if i + 1 < len(voiced):
            end = min(end, float(voiced[i + 1]["dub_start"]) - 0.001)
        end = max(end, start + 0.1)
        lines = wrap_text(str(seg["translated_text"]).strip(), width)
        if rtl:
            lines = [f"{RLM}{line}{RLM}" for line in lines]
        cues.append(Cue(start=start, end=end, lines=lines))
    return cues


def _vtt_escape(line: str) -> str:
    return line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def to_vtt(cues: Sequence[Cue]) -> str:
    parts = ["WEBVTT", ""]
    for i, cue in enumerate(cues, start=1):
        parts.append(str(i))
        parts.append(f"{format_timestamp(cue.start, 'vtt')} --> {format_timestamp(cue.end, 'vtt')}")
        parts.extend(_vtt_escape(line) for line in cue.lines)
        parts.append("")
    return "\n".join(parts)


def to_srt(cues: Sequence[Cue]) -> str:
    parts: list[str] = []
    for i, cue in enumerate(cues, start=1):
        parts.append(str(i))
        parts.append(f"{format_timestamp(cue.start, 'srt')} --> {format_timestamp(cue.end, 'srt')}")
        parts.extend(cue.lines)
        parts.append("")
    return "\n".join(parts)
