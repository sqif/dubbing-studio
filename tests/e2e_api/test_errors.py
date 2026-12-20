"""Error cases: synchronous upload errors (4xx, no job created) and jobs that fail later.

Every error body must be {"error": {"code": ..., "message": "<non-empty sentence>"}}
(checked by assert_error / assert_job_failed).
"""
from __future__ import annotations

import uuid

import pytest

from api_helpers import (
    assert_error,
    assert_job_failed,
    raw_multipart_post,
    run_job,
    upload,
)


# ---------------------------------------------------------------- 415 UNSUPPORTED_FILE
def test_text_file_is_rejected(backend, text_media):
    r = upload(backend.client, text_media.not_a_video, "fr", content_type="text/plain")
    assert_error(r, 415, "UNSUPPORTED_FILE")


def test_text_content_with_mp4_name_is_rejected(backend, media):
    # needs ffprobe on the backend side, hence the `media` fixture (skips without FFmpeg)
    r = upload(backend.client, media.fake_mp4, "fr", content_type="video/mp4")
    assert_error(r, 415, "UNSUPPORTED_FILE")


# ---------------------------------------------------------------- 413 FILE_TOO_LARGE
def test_upload_over_max_upload_mb_is_rejected(backend_factory, media):
    server = backend_factory(MAX_UPLOAD_MB=1)
    limits = server.health().get("limits") or {}
    assert float(limits.get("max_upload_mb")) == 1, f"MAX_UPLOAD_MB=1 not applied: {limits}"
    size = media.sample_mp4.stat().st_size
    assert size > 1.5 * 1024 * 1024, f"fixture is only {size} bytes; it must exceed the 1 MB limit"
    r = raw_multipart_post(server.base_url, "/api/jobs",
                           {"target_language": "fr", "consent": "true"},
                           media.sample_mp4, content_type="video/mp4")
    assert_error(r, 413, "FILE_TOO_LARGE")
    assert server.client.get("/api/health").status_code == 200, "server unhealthy after the 413"


# ---------------------------------------------------------------- 422 upload errors
def test_video_over_max_duration_is_rejected(backend_factory, media):
    server = backend_factory(MAX_DURATION_SEC=10)
    limits = server.health().get("limits") or {}
    assert float(limits.get("max_duration_sec")) == 10, f"MAX_DURATION_SEC=10 not applied: {limits}"
    r = upload(server.client, media.long_12s, "fr")
    assert_error(r, 422, "VIDEO_TOO_LONG")


def test_video_without_audio_is_rejected(backend, media):
    r = upload(backend.client, media.no_audio, "fr")
    assert_error(r, 422, "NO_AUDIO_TRACK")


@pytest.mark.parametrize("lang", ["xx", "de", "zh"])
def test_unsupported_target_language_is_rejected(backend, media, lang):
    r = upload(backend.client, media.no_speech, lang)  # a small but valid video
    assert_error(r, 422, "UNSUPPORTED_LANGUAGE")


def test_missing_target_language_is_rejected(backend, media):
    # assumption: a missing target_language is "not in the list" -> UNSUPPORTED_LANGUAGE
    r = upload(backend.client, media.no_speech, None)
    assert_error(r, 422, "UNSUPPORTED_LANGUAGE")


@pytest.mark.parametrize("consent", [None, "false"], ids=["missing", "false"])
def test_upload_without_consent_is_rejected(backend, media, consent):
    r = upload(backend.client, media.no_speech, "fr", consent=consent)
    assert_error(r, 422, "CONSENT_REQUIRED")


# ---------------------------------------------------------------- jobs that fail
def test_video_without_speech_fails_with_no_speech(backend, media):
    run = run_job(backend.client, media.no_speech, "fr")
    err = assert_job_failed(run.final, "NO_SPEECH")
    assert "speech" in err["message"].lower(), f"the message should mention speech: {err}"
    # contract: a failed job keeps the stage that was running
    assert run.final.get("stage") == "transcribing", run.final
    r = backend.client.get(f"/api/jobs/{run.job_id}/result")
    assert_error(r, 409, "RESULT_NOT_READY")


def test_target_equal_to_detected_language_fails_with_same_language(backend_factory, media):
    server = backend_factory(MOCK_SOURCE_LANGUAGE="en")
    run = run_job(server.client, media.sample_mp4, "en")
    assert_job_failed(run.final, "SAME_LANGUAGE")
    assert run.final.get("source_language") in (None, "en"), run.final


# ---------------------------------------------------------------- 404 JOB_NOT_FOUND
@pytest.mark.parametrize("suffix", ["", "/original", "/result", "/transcript",
                                    "/subtitles.vtt", "/subtitles.srt"])
def test_unknown_job_id_is_404(backend, suffix):
    r = backend.client.get(f"/api/jobs/{uuid.uuid4().hex}{suffix}")
    assert_error(r, 404, "JOB_NOT_FOUND")

