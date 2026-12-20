"""The whole pipeline in mock mode on a generated clip (no network, no keys)."""
import json
import subprocess
import uuid

import pytest

from app import media
from app.config import get_settings
from app.pipeline import run_job
from app.queue import JobStore

pytestmark = pytest.mark.requires_ffmpeg


def make_job(settings, store, src, target, **kw):
    job_id = uuid.uuid4().hex
    job_dir = settings.jobs_dir / job_id
    job_dir.mkdir(parents=True)
    dst = job_dir / "input.mp4"
    dst.write_bytes(src.read_bytes())
    info = media.probe(dst)
    store.create_job(job_id=job_id, filename="clip.mp4", input_name="input.mp4", target_language=target,
                     duration_sec=info.duration, width=info.width, height=info.height, fps=info.fps,
                     fps_str=info.fps_str, video_codec=info.video_codec, **kw)
    assert store.claim("test")["id"] == job_id
    return job_id, job_dir


@pytest.mark.parametrize("target", ["ar", "fr"])
def test_mock_run_completes(settings_env, make_video, target):
    settings = settings_env()
    store = JobStore(settings.db_path)
    src = make_video("speech.mp4", duration=8.0, tone_pattern=(2.0, 1.0), size="320x240")
    job_id, job_dir = make_job(settings, store, src, target, burn_subtitles=(target == "ar"))
    run_job(job_id, store, settings)

    job = store.get(job_id)
    assert job["status"] == "completed", (job["error_code"], job["error_message"])
    assert job["source_language"] == "en" and job["speakers"] == 1
    assert job["metrics"]["lines"] == 3
    assert job["metrics"]["max_end_offset"] <= 0.3
    assert job["metrics"]["max_start_offset"] <= 0.3

    info = media.probe(job_dir / "result.mp4")
    assert (info.width, info.height) == (320, 240) and info.has_audio
    assert info.duration == pytest.approx(8.0, abs=0.2)
    streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name:stream_tags=language",
                              "-of", "json", str(job_dir / "result.mp4")], capture_output=True, text=True)
    kinds = {(s["codec_type"], s.get("codec_name")) for s in json.loads(streams.stdout)["streams"]}
    assert ("subtitle", "mov_text") in kinds and ("audio", "aac") in kinds and ("video", "h264") in kinds

    transcript = json.loads((job_dir / "transcript.json").read_text(encoding="utf-8"))
    sentence = {"ar": "هذا هو السطر رقم {n}.", "fr": "Ceci est la ligne {n}."}[target]
    for i, seg in enumerate(transcript["segments"]):
        assert seg["translated_text"].startswith(sentence.format(n=i + 1))
        assert seg["end_offset"] <= 0.3
    vtt = (job_dir / "subtitles.vtt").read_text(encoding="utf-8")
    assert vtt.startswith("WEBVTT")
    if target == "ar":
        assert "\u200f" in vtt
    # testsrc2 has no face -> lip-sync is skipped with a warning
    assert any("face" in w.lower() for w in job["warnings"])


def test_no_speech_fails_in_transcribing(settings_env, make_video):
    settings = settings_env()
    store = JobStore(settings.db_path)
    src = make_video("quiet.mp4", duration=3.0, tone_pattern=(0.0, 1.0))
    job_id, _ = make_job(settings, store, src, "es")
    run_job(job_id, store, settings)
    job = store.get(job_id)
    assert (job["status"], job["stage"], job["error_code"]) == ("failed", "transcribing", "NO_SPEECH")


def test_same_language_fails(settings_env, make_video):
    settings = settings_env(MOCK_SOURCE_LANGUAGE="fr")
    store = JobStore(settings.db_path)
    src = make_video("fr.mp4", duration=3.0)
    job_id, _ = make_job(settings, store, src, "fr")
    run_job(job_id, store, settings)
    assert store.get(job_id)["error_code"] == "SAME_LANGUAGE"


def test_missing_key_is_reported_at_job_start(settings_env, make_video):
    settings = settings_env(DUBBING_MOCK=0, SEPARATION_PROVIDER="replicate", REPLICATE_API_TOKEN="",
                            STT_PROVIDER="mock", TRANSLATION_PROVIDER="mock", TTS_PROVIDER="mock",
                            LIPSYNC_PROVIDER="mock")
    store = JobStore(settings.db_path)
    src = make_video("k.mp4", duration=2.0)
    job_id, _ = make_job(settings, store, src, "fr")
    run_job(job_id, store, settings)
    job = store.get(job_id)
    assert job["error_code"] == "MISSING_API_KEY" and "REPLICATE_API_TOKEN" in job["error_message"]


def test_lipsync_path_with_a_face_in_part_of_the_video(settings_env, make_video, monkeypatch):
    """testsrc2 has no face, so pretend one is visible from 2 s to 6 s: that part goes through
    the (mock) lip-sync and is stitched back frame-exactly."""
    from app import faces

    def fake_detect(path, width, height, duration, *, sample_fps=faces.SAMPLE_FPS, progress=None):
        times = [i / sample_fps for i in range(int(duration * sample_fps))]
        return times, [2.0 <= t < 6.0 for t in times]

    monkeypatch.setattr(faces, "detect_faces", fake_detect)
    settings = settings_env()
    store = JobStore(settings.db_path)
    src = make_video("face.mp4", duration=9.0, tone_pattern=(2.0, 1.0), size="320x240", rate=30)
    job_id, job_dir = make_job(settings, store, src, "ru")
    run_job(job_id, store, settings)

    job = store.get(job_id)
    assert job["status"] == "completed", (job["error_code"], job["error_message"])
    assert 0.2 < job["metrics"]["lipsync_coverage"] < 1.0
    assert any(w.startswith("No face visible from") for w in job["warnings"]), job["warnings"]
    assert media.count_frames(job_dir / "result.mp4") == media.count_frames(src) == 270
    info = media.probe(job_dir / "result.mp4")
    assert (info.width, info.height, info.fps_str) == (320, 240, "30/1")
