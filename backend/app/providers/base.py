"""Provider interfaces. Each pipeline step talks to one of these, chosen in providers/__init__.py."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from ..segments import Segment, Word


@dataclass
class SeparationResult:
    voice: Path
    background: Path | None
    warnings: list[str] = field(default_factory=list)


@dataclass
class SttResult:
    language: str | None            # as the provider returned it (normalized by the pipeline)
    words: list[Word] = field(default_factory=list)
    segments: list[Segment] | None = None   # set by providers that produce lines directly (mock)


@dataclass
class TranslationLine:
    index: int
    speaker: str
    text: str
    seconds: float
    max_chars: int


class SeparationProvider(ABC):
    name = "base"

    @abstractmethod
    def separate(self, audio_wav: Path, work_dir: Path) -> SeparationResult:
        """Split the extracted audio into a voice stem and a background stem."""


class SttProvider(ABC):
    name = "base"

    @abstractmethod
    def transcribe(self, voice_path: Path, work_dir: Path) -> SttResult:
        """Speech-to-text with word timestamps, speakers (if available) and language."""


class TranslationProvider(ABC):
    name = "base"

    @abstractmethod
    def translate(self, lines: list[TranslationLine], source_language: str | None,
                  target_language: str) -> list[str]:
        """One translation per line, in order."""

    @abstractmethod
    def shorten(self, text: str, max_chars: int, target_language: str,
                source_text: str | None = None) -> str:
        """A shorter version of a translated line (at most ``max_chars`` characters)."""

    @abstractmethod
    def expand(self, text: str, min_chars: int, target_language: str,
               source_text: str | None = None) -> str:
        """A slightly fuller version of a translated line (about ``min_chars`` characters)."""


class TtsProvider(ABC):
    name = "base"
    supports_speed = False
    speed_range: tuple[float, float] | None = None
    file_extension = "wav"

    def prepare_voices(self, speakers: list[str], samples: dict[str, Path],
                       target_language: str, profiles: dict | None = None) -> list[str]:
        """Pick or clone one voice per speaker. ``samples`` has a clip for speakers that may be
        cloned; ``profiles`` (speaker -> voice_match.VoiceProfile) helps pick the closest stock
        voice. Returns warnings for the user."""
        return []

    def uses_stock_voice(self, speaker: str) -> bool:
        """True when ``speaker`` got a stock voice (not a clone), so its pitch may be matched."""
        return False

    @abstractmethod
    def synthesize(self, text: str, speaker: str, target_language: str, out_path: Path,
                   speed: float = 1.0) -> Path:
        """Write the spoken ``text`` to ``out_path`` (any format FFmpeg can read)."""

    def cleanup(self) -> None:
        """Release anything created for this job (e.g. delete cloned voices)."""


class LipsyncProvider(ABC):
    name = "base"

    @abstractmethod
    def sync(self, video_path: Path, audio_path: Path, out_path: Path) -> Path:
        """Return a video whose mouth movements match ``audio_path``."""
