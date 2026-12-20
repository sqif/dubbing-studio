"""Lip-sync: LatentSync on Replicate, or Wav2Lip locally."""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from .. import media
from ..errors import DubbingError
from .base import LipsyncProvider
from .replicate_api import MAX_UPLOAD_BYTES, ReplicateRunner, check_upload_size

log = logging.getLogger(__name__)


class ReplicateLatentSync(LipsyncProvider):
    """``bytedance/latentsync``: inputs ``video`` (mp4), ``audio`` (wav/mp3/aac/m4a),
    ``guidance_scale`` (default 1), ``seed`` (0 = random); output one mp4."""

    name = "replicate"

    def __init__(self, runner: ReplicateRunner, model_ref: str, timeout_sec: float = 900.0) -> None:
        self.runner = runner
        self.model_ref = model_ref
        self.timeout_sec = timeout_sec

    def sync(self, video_path: Path, audio_path: Path, out_path: Path) -> Path:
        upload = video_path
        if video_path.stat().st_size > MAX_UPLOAD_BYTES * 0.95:
            upload = media.shrink_for_upload(
                video_path, video_path.with_name(video_path.stem + "_upload.mp4"),
                int(MAX_UPLOAD_BYTES * 0.9), media.media_duration(video_path),
            )
        check_upload_size(upload, "video")
        output = self.runner.run(
            self.model_ref,
            lambda stack: {
                "video": stack.enter_context(open(upload, "rb")),
                "audio": stack.enter_context(open(audio_path, "rb")),
            },
            what="lip-sync (LatentSync)",
            timeout_sec=self.timeout_sec,
        )
        return self.runner.download(output, out_path, "lip-sync")


class LocalWav2Lip(LipsyncProvider):
    """``python inference.py`` in WAV2LIP_DIR, using the Wav2Lip environment's interpreter."""

    name = "wav2lip"

    def __init__(self, wav2lip_dir: str, checkpoint: str, python: str = "python") -> None:
        self.dir = Path(wav2lip_dir)
        self.checkpoint = checkpoint
        self.python = python or "python"

    def sync(self, video_path: Path, audio_path: Path, out_path: Path) -> Path:
        (self.dir / "temp").mkdir(exist_ok=True)  # inference.py writes there but never creates it
        cmd = [self.python, "inference.py", "--checkpoint_path", str(self.checkpoint),
               "--face", str(video_path), "--audio", str(audio_path), "--outfile", str(out_path),
               "--pads", "0", "20", "0", "0"]
        log.info("running Wav2Lip: %s", " ".join(cmd))
        try:
            proc = subprocess.run(cmd, cwd=str(self.dir), capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=3600)
        except FileNotFoundError as exc:
            raise DubbingError("INTERNAL_ERROR",
                               f"WAV2LIP_PYTHON ({self.python}) was not found.") from exc
        except subprocess.TimeoutExpired as exc:
            raise DubbingError("PROVIDER_ERROR", "Wav2Lip took longer than an hour and was stopped.") from exc
        if proc.returncode != 0 or not out_path.exists():
            log.error("Wav2Lip failed:\n%s\n%s", proc.stdout, proc.stderr)
            tail = " | ".join((proc.stderr or proc.stdout).strip().splitlines()[-2:])[:300]
            raise DubbingError("PROVIDER_ERROR", f"Wav2Lip failed: {tail}")
        return out_path
