"""Turning word timestamps from speech-to-text into sentence-sized lines."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable, Sequence

PAUSE_SPLIT_SEC = 0.6
MAX_SEGMENT_SEC = 12.0
MIN_PIECE_SEC = 1.0

_SENTENCE_END = (".", "!", "?", "…", "。", "！", "？", "؟", "۔", "‼", "⁇", "⁈", "⁉", "।")
_CLAUSE_END = (",", ";", ":", "—", "–", "،", "؛", "，", "；", "、")
_TRAILING_CLOSERS = "\"'”’»)]}›"
_NO_SPACE_BEFORE = set(",.!?;:…%)]}»”’،؛؟。！？，；、")
_ABBREVIATIONS = {
    "mr.", "mrs.", "ms.", "dr.", "prof.", "st.", "vs.", "etc.", "e.g.", "i.e.", "jr.", "sr.",
    "no.", "approx.", "u.s.", "a.m.", "p.m.", "inc.", "ltd.", "co.", "mt.", "fig.",
}


@dataclass
class Word:
    text: str
    start: float
    end: float
    speaker: str | None = None


@dataclass
class Segment:
    index: int
    start: float
    end: float
    speaker: str
    text: str

    @property
    def duration(self) -> float:
        return self.end - self.start


def _strip_closers(text: str) -> str:
    return text.rstrip(_TRAILING_CLOSERS)


def ends_sentence(word: str) -> bool:
    token = _strip_closers(word.strip())
    if not token:
        return False
    if token.lower() in _ABBREVIATIONS:
        return False
    return token.endswith(_SENTENCE_END)


def ends_clause(word: str) -> bool:
    return _strip_closers(word.strip()).endswith(_CLAUSE_END)


def _is_cjk(ch: str) -> bool:
    if not ch:
        return False
    name = unicodedata.name(ch, "")
    return any(tag in name for tag in ("CJK", "HIRAGANA", "KATAKANA", "HANGUL", "THAI"))


def join_words(words: Iterable[str]) -> str:
    out = ""
    for raw in words:
        token = raw.strip()
        if not token:
            continue
        if not out:
            out = token
        elif token[0] in _NO_SPACE_BEFORE or (_is_cjk(out[-1]) and _is_cjk(token[0])):
            out += token
        else:
            out += " " + token
    return re.sub(r"\s+", " ", out).strip()


def _natural_key(value: str) -> list:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", value)]


def speaker_labels(raw_ids: Iterable[str]) -> dict[str, str]:
    """Map provider speaker ids ("speaker_0", "speaker_1", ...) to "S1", "S2", ... ."""
    unique = sorted({str(r) for r in raw_ids}, key=_natural_key)
    return {raw: f"S{i + 1}" for i, raw in enumerate(unique)}


def _fill_speakers(words: list[Word]) -> list[str]:
    """Speaker per word; words without one take the nearest previous (else next) speaker."""
    known = [w.speaker for w in words]
    filled: list[str | None] = []
    last = None
    for spk in known:
        if spk is not None and str(spk) != "":
            last = str(spk)
        filled.append(last)
    nxt = None
    for i in range(len(filled) - 1, -1, -1):
        if known[i] is not None and str(known[i]) != "":
            nxt = str(known[i])
        if filled[i] is None:
            filled[i] = nxt
    return [s if s is not None else "speaker" for s in filled]


def _has_content(text: str) -> bool:
    return any(ch.isalnum() for ch in text)


def _split_long(group: list[Word], max_len: float) -> list[list[Word]]:
    if len(group) < 2 or group[-1].end - group[0].start <= max_len:
        return [group]
    best_i, best_score = None, float("-inf")
    total = group[-1].end - group[0].start
    for i in range(len(group) - 1):
        left = group[i].end - group[0].start
        right = group[-1].end - group[i + 1].start
        gap = max(0.0, group[i + 1].start - group[i].end)
        score = gap
        if ends_clause(group[i].text):
            score += 0.5
        if left < MIN_PIECE_SEC or right < MIN_PIECE_SEC:
            score -= 10.0
        score -= abs(left - right) / (10.0 * max(total, 1e-6))  # prefer the middle on ties
        if score > best_score:
            best_i, best_score = i, score
    assert best_i is not None
    return _split_long(group[: best_i + 1], max_len) + _split_long(group[best_i + 1 :], max_len)


def build_segments(
    words: Sequence[Word],
    *,
    pause_sec: float = PAUSE_SPLIT_SEC,
    max_len: float = MAX_SEGMENT_SEC,
) -> list[Segment]:
    """Group words into lines.

    A new line starts after sentence punctuation, when the speaker changes, or after a pause of
    at least ``pause_sec``. Lines longer than ``max_len`` are split at the best internal pause
    or comma. Lines with no letters or digits are dropped.
    """
    clean = [
        Word(w.text.strip(), float(w.start), float(w.end), w.speaker)
        for w in words
        if w.text and w.text.strip() and w.start is not None and w.end is not None
        and float(w.end) >= float(w.start)
    ]
    clean.sort(key=lambda w: (w.start, w.end))
    if not clean:
        return []
    raw_speakers = _fill_speakers(clean)
    labels = speaker_labels(raw_speakers)

    groups: list[tuple[str, list[Word]]] = []
    current: list[Word] = []
    current_spk: str | None = None
    for word, raw in zip(clean, raw_speakers):
        spk = labels[raw]
        if current:
            pause = word.start - current[-1].end
            if spk != current_spk or pause >= pause_sec or ends_sentence(current[-1].text):
                groups.append((current_spk or "S1", current))
                current = []
        if not current:
            current_spk = spk
        current.append(word)
    if current:
        groups.append((current_spk or "S1", current))

    segments: list[Segment] = []
    for spk, group in groups:
        for piece in _split_long(group, max_len):
            text = join_words(w.text for w in piece)
            if not _has_content(text):
                continue
            segments.append(
                Segment(index=len(segments), start=round(piece[0].start, 3),
                        end=round(piece[-1].end, 3), speaker=spk, text=text)
            )
    return segments


def mock_segments(intervals: Sequence[tuple[float, float]]) -> list[Segment]:
    """Mock speech-to-text (contract): one "Line N" per non-silent stretch.

    Speaker is S1, or S2 for odd N when there are at least 4 stretches (N is 1-based).
    """
    many = len(intervals) >= 4
    out = []
    for i, (start, end) in enumerate(intervals):
        n = i + 1
        out.append(Segment(index=i, start=round(start, 3), end=round(end, 3),
                           speaker="S2" if (many and n % 2 == 1) else "S1", text=f"Line {n}"))
    return out


def renumber(segments: Sequence[Segment]) -> list[Segment]:
    ordered = sorted(segments, key=lambda s: (s.start, s.end))
    return [Segment(i, s.start, s.end, s.speaker, s.text) for i, s in enumerate(ordered)]
