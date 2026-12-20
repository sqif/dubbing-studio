"""Mock providers (DUBBING_MOCK=1): local stand-ins with the exact behaviour in the contract.

No network call, no API key; only FFmpeg (and numpy) are needed.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from .. import media
from ..segments import mock_segments
from .base import (LipsyncProvider, SeparationProvider, SeparationResult, SttProvider, SttResult,
                   TranslationLine, TranslationProvider, TtsProvider)

MOCK_SENTENCES = {
    "ar": "هذا هو السطر رقم {n}.",
    "fr": "Ceci est la ligne {n}.",
    "ru": "Это строка номер {n}.",
    "es": "Esta es la línea {n}.",
    "en": "This is line {n}.",
}
MOCK_FILLERS = {"ar": "نعم", "fr": "oui", "ru": "да", "es": "sí", "en": "yes"}
MOCK_TTS_CHARS_PER_SEC = 14.0


class MockSeparation(SeparationProvider):
    """Band split at 300 Hz: highpass -> voice, lowpass -> background."""

    name = "mock"

    def separate(self, audio_wav: Path, work_dir: Path) -> SeparationResult:
        voice, background = work_dir / "stem_vocals.wav", work_dir / "stem_background.wav"
        media.band_split(audio_wav, voice, background, cutoff_hz=300)
        return SeparationResult(voice=voice, background=background)


class MockStt(SttProvider):
    """silencedetect (-30 dB, d=0.35) on the voice stem; each stretch >= 0.3 s is "Line N"."""

    name = "mock"

    def __init__(self, source_language: str) -> None:
        self.source_language = source_language

    def transcribe(self, voice_path: Path, work_dir: Path) -> SttResult:
        duration = media.media_duration(voice_path)
        stderr = media.silencedetect(voice_path, noise_db=-30.0, min_silence=0.35)
        intervals = media.speech_intervals(media.parse_silencedetect(stderr), duration, min_len=0.3)
        return SttResult(language=self.source_language, words=[], segments=mock_segments(intervals))


def mock_expand(text: str, min_chars: int, target_language: str) -> str:
    filler = MOCK_FILLERS.get(target_language, "yes")
    out = text
    while len(out) < min_chars:
        out += " " + filler
    return out


class MockTranslator(TranslationProvider):
    name = "mock"

    def translate(self, lines: list[TranslationLine], source_language: str | None,
                  target_language: str) -> list[str]:
        template = MOCK_SENTENCES.get(target_language, MOCK_SENTENCES["en"])
        return [template.format(n=line.index + 1) for line in lines]

    def shorten(self, text: str, max_chars: int, target_language: str,
                source_text: str | None = None) -> str:
        return text  # the mock sentences are fixed; the fitter then speeds up or trims

    def expand(self, text: str, min_chars: int, target_language: str,
               source_text: str | None = None) -> str:
        return mock_expand(text, min_chars, target_language)


class MockTts(TtsProvider):
    """A 440 Hz tone lasting len(text) / 14 seconds."""

    name = "mock"
    supports_speed = False
    speed_range = None
    file_extension = "wav"

    def synthesize(self, text: str, speaker: str, target_language: str, out_path: Path,
                   speed: float = 1.0) -> Path:
        from .. import audio

        seconds = max(0.05, len(text) / MOCK_TTS_CHARS_PER_SEC)
        return audio.save_wav(out_path, audio.tone(seconds, 440.0))


class MockLipsync(LipsyncProvider):
    """Returns the chunk unchanged (the pipeline re-encodes it to the common chunk format)."""

    name = "mock"

    def sync(self, video_path: Path, audio_path: Path, out_path: Path) -> Path:
        shutil.copyfile(video_path, out_path)
        return out_path
