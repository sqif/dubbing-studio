"""Provider factory. ``DUBBING_MOCK=1`` forces every step to its mock."""
from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from pathlib import Path

from ..config import PROVIDER_CHOICES, Settings
from ..errors import DubbingError
from .base import (LipsyncProvider, SeparationProvider, SttProvider, TranslationProvider,
                   TtsProvider)

# Which key each hosted provider needs. ANTHROPIC_API_KEY is not listed: the Anthropic SDK can
# also use an `ant auth login` profile, so a missing key is reported when the SDK fails to
# authenticate (AuthenticationError -> MISSING_API_KEY) instead of up front.
_REQUIRED_KEYS = {
    ("separation", "replicate"): ("replicate_api_token", "REPLICATE_API_TOKEN"),
    ("stt", "elevenlabs"): ("elevenlabs_api_key", "ELEVENLABS_API_KEY"),
    ("tts", "elevenlabs"): ("elevenlabs_api_key", "ELEVENLABS_API_KEY"),
    ("lipsync", "replicate"): ("replicate_api_token", "REPLICATE_API_TOKEN"),
}


@dataclass
class Providers:
    names: dict[str, str]
    separation: SeparationProvider
    stt: SttProvider
    translation: TranslationProvider
    tts: TtsProvider
    lipsync: LipsyncProvider | None  # None = lip-sync off (LIPSYNC_PROVIDER=none)


def check_configuration(settings: Settings) -> dict[str, str]:
    """Validate provider names, keys and local installs before any expensive work."""
    names = settings.providers()
    for kind, name in names.items():
        if name not in PROVIDER_CHOICES[kind]:
            raise DubbingError(
                "INTERNAL_ERROR",
                f"Unknown {kind.upper()}_PROVIDER '{name}'. Use one of: {', '.join(PROVIDER_CHOICES[kind])}.",
            )
    missing: list[str] = []
    for kind, name in names.items():
        need = _REQUIRED_KEYS.get((kind, name))
        if need and not (getattr(settings, need[0]) or "").strip() and need[1] not in missing:
            missing.append(need[1])
    if missing:
        raise DubbingError(
            "MISSING_API_KEY",
            f"Missing API key: set {' and '.join(missing)} in backend/.env (or set DUBBING_MOCK=1 "
            "to try the app without keys).",
        )
    if names["separation"] == "demucs" and importlib.util.find_spec("demucs") is None:
        raise DubbingError("INTERNAL_ERROR", "SEPARATION_PROVIDER=demucs needs the demucs package: "
                                             "pip install -r requirements-local.txt")
    if names["tts"] == "xtts" and importlib.util.find_spec("TTS") is None:
        raise DubbingError("INTERNAL_ERROR", "TTS_PROVIDER=xtts needs the coqui-tts package: "
                                             "pip install -r requirements-xtts.txt")
    if names["stt"] == "whisper_local" and importlib.util.find_spec("faster_whisper") is None:
        raise DubbingError("INTERNAL_ERROR", "STT_PROVIDER=whisper_local needs faster-whisper: "
                                             "pip install -r requirements-local.txt")
    if names["lipsync"] == "wav2lip":
        if not settings.wav2lip_dir or not (Path(settings.wav2lip_dir) / "inference.py").exists():
            raise DubbingError("INTERNAL_ERROR",
                               "LIPSYNC_PROVIDER=wav2lip needs WAV2LIP_DIR pointing at a Wav2Lip checkout.")
        if not settings.wav2lip_checkpoint or not Path(settings.wav2lip_checkpoint).exists():
            raise DubbingError("INTERNAL_ERROR",
                               "LIPSYNC_PROVIDER=wav2lip needs WAV2LIP_CHECKPOINT (the .pth file).")
    return names


def build_providers(settings: Settings, job_id: str) -> Providers:
    names = check_configuration(settings)

    replicate_runner = None
    eleven = None

    def runner():
        nonlocal replicate_runner
        if replicate_runner is None:
            from .replicate_api import ReplicateRunner

            replicate_runner = ReplicateRunner(settings.replicate_api_token or "")
        return replicate_runner

    def eleven_client():
        nonlocal eleven
        if eleven is None:
            from .elevenlabs import ElevenLabsClient

            eleven = ElevenLabsClient(settings.elevenlabs_api_key or "", settings.elevenlabs_base_url)
        return eleven

    # separation
    if names["separation"] == "mock":
        from .mock import MockSeparation
        separation: SeparationProvider = MockSeparation()
    elif names["separation"] == "replicate":
        from .separation import ReplicateDemucs
        separation = ReplicateDemucs(runner(), settings.replicate_demucs_model)
    elif names["separation"] == "demucs":
        from .separation import LocalDemucs
        separation = LocalDemucs()
    else:
        from .separation import NoSeparation
        separation = NoSeparation()

    # speech-to-text
    if names["stt"] == "mock":
        from .mock import MockStt
        stt: SttProvider = MockStt(settings.mock_source_language)
    elif names["stt"] == "elevenlabs":
        from .stt import ElevenLabsStt
        stt = ElevenLabsStt(eleven_client(), settings.elevenlabs_stt_model)
    else:
        from .stt import WhisperLocalStt
        stt = WhisperLocalStt(settings.whisper_model, settings.whisper_device,
                              settings.whisper_compute_type)

    # translation
    if names["translation"] == "mock":
        from .mock import MockTranslator
        translation: TranslationProvider = MockTranslator()
    else:
        from .translation import AnthropicTranslator
        translation = AnthropicTranslator(settings.anthropic_model, settings.anthropic_api_key)

    # text-to-speech
    if names["tts"] == "mock":
        from .mock import MockTts
        tts: TtsProvider = MockTts()
    elif names["tts"] == "xtts":
        from .xtts import XttsTts
        tts = XttsTts(device=settings.xtts_device)
    else:
        from .tts import ElevenLabsTts
        presets = [v.strip() for v in settings.elevenlabs_preset_voices.split(",") if v.strip()]
        tts = ElevenLabsTts(eleven_client(), settings.elevenlabs_tts_model, job_id=job_id,
                            preset_voices=presets, stability=settings.elevenlabs_stability,
                            style=settings.elevenlabs_style)

    # lip-sync
    lipsync: LipsyncProvider | None
    if names["lipsync"] == "mock":
        from .mock import MockLipsync
        lipsync = MockLipsync()
    elif names["lipsync"] == "replicate":
        from .lipsync import ReplicateLatentSync
        lipsync = ReplicateLatentSync(runner(), settings.replicate_lipsync_model)
    elif names["lipsync"] == "wav2lip":
        from .lipsync import LocalWav2Lip
        lipsync = LocalWav2Lip(settings.wav2lip_dir or "", settings.wav2lip_checkpoint or "",
                               settings.wav2lip_python or "python")
    else:
        lipsync = None

    return Providers(names=names, separation=separation, stt=stt, translation=translation,
                     tts=tts, lipsync=lipsync)
