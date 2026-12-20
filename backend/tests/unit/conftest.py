"""Shared fixtures. Tests marked ``requires_ffmpeg`` are skipped when ffmpeg/ffprobe are missing."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Environment variables win over backend/.env, so a developer's real keys never matter here.
_SESSION_TMP = Path(tempfile.mkdtemp(prefix="dubbing-unit-"))
os.environ["DATA_DIR"] = str(_SESSION_TMP / "data")
os.environ["EMBEDDED_WORKER"] = "0"
os.environ["DUBBING_MOCK"] = "1"
os.environ["MOCK_SOURCE_LANGUAGE"] = "en"
os.environ["MAX_UPLOAD_MB"] = "500"
os.environ["MAX_DURATION_SEC"] = "300"

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_SESSION_TMP, ignore_errors=True)


def pytest_collection_modifyitems(config, items):
    if HAVE_FFMPEG:
        return
    skip = pytest.mark.skip(reason="ffmpeg/ffprobe not found on PATH")
    for item in items:
        if "requires_ffmpeg" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def settings_env(monkeypatch, tmp_path):
    """Point settings at a fresh DATA_DIR; call the fixture with extra env vars to change more."""
    from app.config import get_settings

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()

    def apply(**env):
        for key, value in env.items():
            monkeypatch.setenv(key, str(value))
        get_settings.cache_clear()
        return get_settings()

    yield apply
    get_settings.cache_clear()


@pytest.fixture
def client(settings_env):
    from fastapi.testclient import TestClient

    from app.main import app

    settings_env()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def make_video(tmp_path):
    """Build a synthetic clip with FFmpeg: make_video(name, duration=6, with_audio=True, ...)."""
    from app import media

    def build(name: str = "clip.mp4", **kwargs) -> Path:
        return media.generate_test_video(tmp_path / name, **kwargs)

    return build
