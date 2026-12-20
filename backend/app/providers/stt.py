"""Speech-to-text: ElevenLabs Scribe (diarization + word timestamps + language) or local Whisper."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from .. import media
from ..errors import DubbingError
from ..segments import Word
from .base import SttProvider, SttResult
from .elevenlabs import ElevenLabsClient

log = logging.getLogger(__name__)


def parse_scribe_response(data: dict) -> SttResult:
    """Words (type == "word") with start/end/speaker_id, plus the detected language_code."""
    if not data.get("words") and isinstance(data.get("transcripts"), list) and data["transcripts"]:
        data = data["transcripts"][0]
    words = []
    for item in data.get("words") or []:
        if item.get("type", "word") != "word":
            continue
        text = str(item.get("text") or "").strip()
        start, end = item.get("start"), item.get("end")
        if not text or start is None or end is None:
            continue
        words.append(Word(text=text, start=float(start), end=float(end),
                          speaker=item.get("speaker_id")))
    return SttResult(language=data.get("language_code"), words=words)


class ElevenLabsStt(SttProvider):
    name = "elevenlabs"

    def __init__(self, client: ElevenLabsClient, model_id: str) -> None:
        self.client = client
        self.model_id = model_id

    def transcribe(self, voice_path: Path, work_dir: Path) -> SttResult:
        upload = media.convert_audio(voice_path, work_dir / "stt_input.wav", sample_rate=16000,
                                     channels=1, codec_args=["-c:a", "pcm_s16le"])
        resp = self.client.request(
            "POST", "/v1/speech-to-text",
            what="speech-to-text",
            data={
                "model_id": self.model_id,
                "diarize": "true",
                "timestamps_granularity": "word",
                "tag_audio_events": "false",
            },
            files={"file": ("voice.wav", upload.read_bytes(), "audio/wav")},
        )
        try:
            data = resp.json()
        except ValueError as exc:
            raise DubbingError("PROVIDER_ERROR", "ElevenLabs speech-to-text returned invalid JSON.") from exc
        return parse_scribe_response(data)


_whisper_lock = threading.Lock()
_whisper_models: dict[tuple, object] = {}


class WhisperLocalStt(SttProvider):
    """faster-whisper on this machine (no diarization: every line is speaker S1)."""

    name = "whisper_local"

    def __init__(self, model_size: str, device: str = "auto", compute_type: str = "auto") -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type

    def _model(self):
        key = (self.model_size, self.device, self.compute_type)
        with _whisper_lock:
            if key not in _whisper_models:
                try:
                    from faster_whisper import WhisperModel  # type: ignore
                except ImportError as exc:
                    raise DubbingError(
                        "INTERNAL_ERROR",
                        "STT_PROVIDER=whisper_local needs faster-whisper: "
                        "pip install -r requirements-local.txt",
                    ) from exc
                log.info("loading faster-whisper %s (%s, %s)", *key)
                _whisper_models[key] = WhisperModel(self.model_size, device=self.device,
                                                    compute_type=self.compute_type)
            return _whisper_models[key]

    def transcribe(self, voice_path: Path, work_dir: Path) -> SttResult:
        upload = media.convert_audio(voice_path, work_dir / "stt_input.wav", sample_rate=16000,
                                     channels=1, codec_args=["-c:a", "pcm_s16le"])
        model = self._model()
        segments, info = model.transcribe(str(upload), word_timestamps=True, vad_filter=True,
                                          beam_size=5)
        segments = list(segments)  # a generator: transcription runs while iterating
        words = [
            Word(text=w.word.strip(), start=float(w.start), end=float(w.end), speaker="S1")
            for seg in segments for w in (seg.words or []) if w.word and w.word.strip()
        ]
        return SttResult(language=getattr(info, "language", None), words=words)
