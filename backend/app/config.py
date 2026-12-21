"""Settings, read from environment variables and ``backend/.env`` (see ``.env.example``)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent

PROVIDER_CHOICES: dict[str, tuple[str, ...]] = {
    "separation": ("replicate", "demucs", "none", "mock"),
    "stt": ("elevenlabs", "whisper_local", "mock"),
    "translation": ("anthropic", "mock"),
    "tts": ("elevenlabs", "xtts", "mock"),
    "lipsync": ("replicate", "wav2lip", "none", "mock"),
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- server, storage, limits -------------------------------------------------------
    data_dir: Path = Path("./data")
    max_upload_mb: int = 500
    max_duration_sec: float = 300.0
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    embedded_worker: bool = True
    worker_poll_sec: float = 1.0
    stale_job_sec: float = 90.0
    log_level: str = "INFO"

    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"

    # --- providers ---------------------------------------------------------------------
    dubbing_mock: bool = False
    separation_provider: str = "replicate"
    stt_provider: str = "elevenlabs"
    translation_provider: str = "anthropic"
    tts_provider: str = "elevenlabs"
    xtts_device: str = "cpu"  # TTS_PROVIDER=xtts runs here; "cuda" if you have an NVIDIA GPU
    lipsync_provider: str = "replicate"
    voice_cloning: bool = True
    pitch_mode: str = "fixed"  # "fixed": one pitch for the whole video (the speaker's average); "line": follow each line
    pitch_match: bool = True  # stock voices: pick the closest one and match the speaker's pitch

    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-opus-5-5"

    elevenlabs_api_key: str | None = None
    elevenlabs_tts_model: str = "eleven_multilingual_v2"
    elevenlabs_stt_model: str = "scribe_v2"
    elevenlabs_base_url: str = "https://api.elevenlabs.io"
    elevenlabs_stability: float = 0.35  # lower = more expressive, less monotone
    elevenlabs_style: float = 0.35      # 0 = neutral delivery; higher = more emotion
    elevenlabs_preset_voices: str = ""  # optional comma-separated premade voice ids

    replicate_api_token: str | None = None
    replicate_lipsync_model: str = "bytedance/latentsync"
    replicate_demucs_model: str = "ryan5453/demucs"
    lipsync_max_chunk_sec: float = 30.0

    wav2lip_dir: str | None = None
    wav2lip_checkpoint: str | None = None
    wav2lip_python: str = "python"  # interpreter of the Wav2Lip environment (Python 3.6 + torch 1.1)

    whisper_model: str = "small"
    whisper_device: str = "auto"
    whisper_compute_type: str = "auto"

    mock_source_language: str = "en"

    # --- derived -----------------------------------------------------------------------
    @property
    def data_path(self) -> Path:
        path = Path(self.data_dir).expanduser()
        if not path.is_absolute():
            path = BACKEND_DIR / path
        return path.resolve()

    @property
    def jobs_dir(self) -> Path:
        return self.data_path / "jobs"

    @property
    def db_path(self) -> Path:
        return self.data_path / "jobs.db"

    @property
    def max_upload_bytes(self) -> int:
        return int(self.max_upload_mb) * 1024 * 1024

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def provider(self, kind: str) -> str:
        """Effective provider name for ``kind``: ``mock`` whenever DUBBING_MOCK=1."""
        if self.dubbing_mock:
            return "mock"
        return str(getattr(self, f"{kind}_provider")).strip().lower()

    def providers(self) -> dict[str, str]:
        return {kind: self.provider(kind) for kind in PROVIDER_CHOICES}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
