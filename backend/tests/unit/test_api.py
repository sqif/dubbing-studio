"""API validation through FastAPI's TestClient (no worker running)."""
import pytest

FORM = {"target_language": "fr", "consent": "true"}


def upload(client, name="clip.mp4", data=b"x" * 100, **fields):
    form = {**FORM, **fields}
    return client.post("/api/jobs", data=form, files={"file": (name, data, "video/mp4")})


def error_code(response):
    body = response.json()
    assert set(body) == {"error"} and set(body["error"]) == {"code", "message"}, body
    return body["error"]["code"]


def test_health_and_languages(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["mock"] is True
    assert body["providers"] == {k: "mock" for k in ("separation", "stt", "translation", "tts", "lipsync")}
    assert body["limits"] == {"max_upload_mb": 500, "max_duration_sec": 300}
    langs = client.get("/api/languages").json()
    assert [lang["code"] for lang in langs] == ["ar", "fr", "ru", "es", "en"]


def test_cors_headers_on_errors(client):
    r = client.get("/api/jobs/" + "0" * 32, headers={"Origin": "http://localhost:3000"})
    assert r.status_code == 404 and error_code(r) == "JOB_NOT_FOUND"
    assert r.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_rejects_wrong_extension(client):
    r = upload(client, name="notes.txt")
    assert r.status_code == 415 and error_code(r) == "UNSUPPORTED_FILE"


def test_rejects_unknown_language_and_missing_consent(client):
    r = upload(client, target_language="de")
    assert r.status_code == 422 and error_code(r) == "UNSUPPORTED_LANGUAGE"
    r = upload(client, consent="false")
    assert r.status_code == 422 and error_code(r) == "CONSENT_REQUIRED"


def test_rejects_too_large_file(settings_env):
    from fastapi.testclient import TestClient

    from app.main import app

    settings_env(MAX_UPLOAD_MB=1)
    with TestClient(app) as client:
        r = upload(client, data=b"\0" * (1024 * 1024 + 10))
        assert r.status_code == 413 and error_code(r) == "FILE_TOO_LARGE"
        assert client.get("/api/health").status_code == 200


def test_unknown_job_and_route(client):
    assert error_code(client.get("/api/jobs/nope")) == "JOB_NOT_FOUND"
    assert client.get("/api/nothing").status_code == 404


def test_no_job_folder_is_left_after_a_rejected_upload(client, settings_env):
    from app.config import get_settings

    upload(client, consent="no")
    jobs = get_settings().jobs_dir
    assert not jobs.exists() or list(jobs.iterdir()) == []


@pytest.mark.requires_ffmpeg
def test_garbage_mp4_is_unsupported(client):
    r = upload(client, data=b"this is not a video" * 10)
    assert r.status_code == 415 and error_code(r) == "UNSUPPORTED_FILE"


@pytest.mark.requires_ffmpeg
def test_no_audio_track(client, make_video):
    path = make_video("silent.mp4", duration=1.0, with_audio=False)
    r = upload(client, data=path.read_bytes())
    assert r.status_code == 422 and error_code(r) == "NO_AUDIO_TRACK"


@pytest.mark.requires_ffmpeg
def test_video_too_long(settings_env, make_video):
    from fastapi.testclient import TestClient

    from app.main import app

    settings_env(MAX_DURATION_SEC=2)
    path = make_video("long.mp4", duration=4.0)
    with TestClient(app) as client:
        r = upload(client, data=path.read_bytes())
        assert r.status_code == 422 and error_code(r) == "VIDEO_TOO_LONG"


@pytest.mark.requires_ffmpeg
def test_upload_creates_a_queued_job_with_range_support(client, make_video):
    path = make_video("talk.mp4", duration=2.0)
    r = upload(client, name="My talk.mp4", data=path.read_bytes(), target_language="ar")
    assert r.status_code == 201, r.text
    job = r.json()
    assert (job["status"], job["stage"], job["rtl"], job["filename"]) == ("queued", "queued", True, "My talk.mp4")
    assert job["result_url"] is None and job["error"] is None and job["warnings"] == []
    assert (job["width"], job["height"]) == (320, 240)

    assert client.get(f"/api/jobs/{job['id']}").json()["id"] == job["id"]
    r = client.get(job["original_url"], headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100
    assert r.headers["content-range"].startswith("bytes 0-99/")
    r = client.get(f"/api/jobs/{job['id']}/result")
    assert r.status_code == 409 and error_code(r) == "RESULT_NOT_READY"
    assert error_code(client.get(f"/api/jobs/{job['id']}/subtitles.vtt")) == "RESULT_NOT_READY"
