"""Voice / background separation: Demucs on Replicate, Demucs locally, or none."""
from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

from .. import media
from ..errors import DubbingError
from .base import SeparationProvider, SeparationResult
from .replicate_api import ReplicateRunner, check_upload_size

log = logging.getLogger(__name__)


class ReplicateDemucs(SeparationProvider):
    """``ryan5453/demucs`` (htdemucs): inputs ``audio``, ``isolate_stem``, ``format``; outputs
    ``vocals`` and ``no_vocals`` (fallback: drums + bass + other)."""

    name = "replicate"

    def __init__(self, runner: ReplicateRunner, model_ref: str) -> None:
        self.runner = runner
        self.model_ref = model_ref

    def separate(self, audio_wav: Path, work_dir: Path) -> SeparationResult:
        upload = media.convert_audio(audio_wav, work_dir / "separation_input.flac",
                                     sample_rate=44100, channels=2, codec_args=["-c:a", "flac"])
        check_upload_size(upload, "audio")
        output = self.runner.run(
            self.model_ref,
            lambda stack: {
                "audio": stack.enter_context(open(upload, "rb")),
                "isolate_stem": "vocals",
                "format": "flac",
            },
            what="voice separation (Demucs)",
            timeout_sec=900,
        )
        if not isinstance(output, dict):
            raise DubbingError("PROVIDER_ERROR",
                               "Replicate voice separation (Demucs) returned an unexpected result.")
        voice = self.runner.download(output.get("vocals"), work_dir / "stem_vocals.flac", "voice separation")
        if output.get("no_vocals"):
            background = self.runner.download(output["no_vocals"], work_dir / "stem_background.flac",
                                              "voice separation")
        else:
            parts = []
            for key in ("drums", "bass", "other"):
                if output.get(key):
                    parts.append(self.runner.download(output[key], work_dir / f"stem_{key}.flac",
                                                      "voice separation"))
            if not parts:
                raise DubbingError("PROVIDER_ERROR",
                                   "Replicate voice separation (Demucs) returned no background stem.")
            background = media.mix_files(parts, work_dir / "stem_background.wav")
        return SeparationResult(voice=voice, background=background)


class LocalDemucs(SeparationProvider):
    """``python -m demucs --two-stems vocals`` (needs requirements-local.txt; GPU recommended)."""

    name = "demucs"

    def separate(self, audio_wav: Path, work_dir: Path) -> SeparationResult:
        out_root = work_dir / "demucs"
        cmd = [sys.executable, "-m", "demucs", "--two-stems", "vocals", "-n", "htdemucs",
               "-o", str(out_root), str(audio_wav)]
        log.info("running %s", " ".join(cmd))
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            log.error("demucs failed:\n%s", proc.stderr)
            tail = " | ".join(proc.stderr.strip().splitlines()[-2:])[:300]
            raise DubbingError("PROVIDER_ERROR", f"Local Demucs voice separation failed: {tail}")
        stem_dir = out_root / "htdemucs" / audio_wav.stem
        voice, background = stem_dir / "vocals.wav", stem_dir / "no_vocals.wav"
        if not voice.exists() or not background.exists():
            raise DubbingError("PROVIDER_ERROR", f"Local Demucs did not write its stems to {stem_dir}.")
        return SeparationResult(voice=voice, background=background)


class NoSeparation(SeparationProvider):
    name = "none"

    def separate(self, audio_wav: Path, work_dir: Path) -> SeparationResult:
        return SeparationResult(
            voice=audio_wav,
            background=None,
            warnings=["Voice separation is off (SEPARATION_PROVIDER=none), so the original "
                      "background music and sound were not kept."],
        )
