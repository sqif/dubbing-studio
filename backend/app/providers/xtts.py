"""Free, local voice cloning with Coqui XTTS-v2 (``TTS_PROVIDER=xtts``).

It clones each speaker from a clip of their own voice, so the dub keeps their timbre, pitch and
accent, with no paid service. It runs on this computer: first use downloads the model (about
1.8 GB); on a CPU it is slow (several times real time).

The XTTS-v2 model is licensed for non-commercial use (Coqui Public Model License,
https://coqui.ai/cpml). Using this provider means accepting those terms, which this module
records for the library through COQUI_TOS_AGREED.
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

from ..errors import DubbingError
from .base import TtsProvider

log = logging.getLogger(__name__)

MODEL_NAME = "tts_models/multilingual/multi-dataset/xtts_v2"
# XTTS language codes for the app's five languages (they are the same codes).
LANGUAGES = {"ar": "ar", "fr": "fr", "ru": "ru", "es": "es", "en": "en"}
REFERENCE_MAX_SEC = 30  # XTTS conditions on at most ~30 s of the reference voice

_model = None
_model_lock = threading.Lock()


def _load_model(device: str):
    """Load XTTS once per process (it takes a while and several GB of memory)."""
    global _model
    with _model_lock:
        if _model is None:
            os.environ.setdefault("COQUI_TOS_AGREED", "1")
            try:
                import torch
                from TTS.api import TTS
            except ImportError as exc:  # pragma: no cover - depends on the install
                raise DubbingError("INTERNAL_ERROR", "TTS_PROVIDER=xtts needs the coqui-tts and torch "
                                   "packages: pip install -r requirements-xtts.txt") from exc
            torch.set_num_threads(max(1, os.cpu_count() or 1))
            log.info("loading XTTS-v2 on %s (the first time this downloads about 1.8 GB)", device)
            _model = TTS(MODEL_NAME).to(device)
        return _model


class XttsTts(TtsProvider):
    name = "xtts"
    supports_speed = True
    speed_range = (0.85, 1.2)
    file_extension = "wav"

    def __init__(self, device: str = "cpu") -> None:
        self.device = device
        self._references: dict[str, Path] = {}
        self._fallback: Path | None = None
        self.line_context: tuple[str | None, str | None] = (None, None)  # unused; set by the pipeline

    def prepare_voices(self, speakers: list[str], samples: dict[str, Path],
                       target_language: str, profiles: dict | None = None) -> list[str]:
        from .. import media

        if target_language not in LANGUAGES:
            raise DubbingError("UNSUPPORTED_LANGUAGE", f"XTTS does not support '{target_language}'.")
        warnings: list[str] = []
        for spk, sample in samples.items():
            ref = sample.with_suffix(".xtts.wav")
            media.convert_audio(sample, ref, sample_rate=24000, channels=1,
                                codec_args=["-t", str(REFERENCE_MAX_SEC), "-c:a", "pcm_s16le"])
            self._references[spk] = ref
        if not self._references:
            raise DubbingError(
                "INTERNAL_ERROR",
                "There is not enough speech in this video to clone a voice from (at least about "
                "10 seconds of one speaker are needed).")
        self._fallback = next(iter(self._references.values()))
        for spk in speakers:
            if spk not in self._references:
                warnings.append(f"{spk} speaks for less than 10 seconds, so another speaker's voice "
                                "was used for them.")
        return warnings

    def uses_stock_voice(self, speaker: str) -> bool:
        return False  # a clone already has the speaker's own pitch: nothing to match afterwards

    def synthesize(self, text: str, speaker: str, target_language: str, out_path: Path,
                   speed: float = 1.0) -> Path:
        model = _load_model(self.device)
        reference = self._references.get(speaker, self._fallback)
        if reference is None:
            raise DubbingError("INTERNAL_ERROR", "No voice was prepared for this speaker.")
        lo, hi = self.speed_range
        try:
            model.tts_to_file(text=text, speaker_wav=str(reference), language=LANGUAGES[target_language],
                              file_path=str(out_path), speed=max(lo, min(hi, speed)))
        except DubbingError:
            raise
        except Exception as exc:
            raise DubbingError("INTERNAL_ERROR", f"Voice cloning failed: {exc}") from exc
        return out_path
