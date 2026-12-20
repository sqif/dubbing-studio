"""Fixtures for the API end-to-end tests.

The real backend is started as a subprocess in mock mode:
    <python> -m uvicorn app.main:app --port <free port>   (cwd = backend/)
    DUBBING_MOCK=1 EMBEDDED_WORKER=1 DATA_DIR=<tmp> + per-test overrides

One default server is shared by the whole session (MOCK_SOURCE_LANGUAGE=de so that none of the
five targets equals the "detected" language). Tests that need other limits or another source
language ask `backend_factory(...)` for their own server; servers are cached by settings.

Environment knobs: E2E_BACKEND_DIR, E2E_BACKEND_PYTHON (default: this interpreter),
E2E_MEDIA_DIR, E2E_SERVER_TIMEOUT (s, default 30), E2E_JOB_TIMEOUT (s per job, default 180),
FFMPEG_PATH / FFPROBE_PATH.
"""
from __future__ import annotations

import os
import re
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import httpx
import pytest

HERE = Path(__file__).resolve().parent
TESTS_DIR = HERE.parent
ROOT_DIR = TESTS_DIR.parent
for _p in (HERE, TESTS_DIR / "fixtures"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import make_samples  # noqa: E402
import media_tools  # noqa: E402
from api_helpers import JobRun, download, json_body, run_job  # noqa: E402

BACKEND_DIR = Path(os.environ.get("E2E_BACKEND_DIR") or ROOT_DIR / "backend").resolve()
BACKEND_PYTHON = os.environ.get("E2E_BACKEND_PYTHON") or sys.executable
MEDIA_DIR = Path(os.environ.get("E2E_MEDIA_DIR") or make_samples.DEFAULT_OUT_DIR).resolve()
SERVER_START_TIMEOUT = float(os.environ.get("E2E_SERVER_TIMEOUT", "30"))

DEFAULT_SERVER_ENV = {
    "MOCK_SOURCE_LANGUAGE": "de",
    "MAX_UPLOAD_MB": "500",
    "MAX_DURATION_SEC": "300",
}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class BackendServer:
    """One uvicorn process running the backend in mock mode."""

    def __init__(self, name: str, env_overrides: dict, work_dir: Path) -> None:
        self.name = name
        self.env_overrides = dict(env_overrides)
        self.work_dir = work_dir
        self.data_dir = work_dir / "data"
        self.log_path = work_dir / "server.log"
        self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.proc: Optional[subprocess.Popen] = None
        self._log = None
        self.client: Optional[httpx.Client] = None

    def start(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.update({
            "DUBBING_MOCK": "1",
            "EMBEDDED_WORKER": "1",
            "DATA_DIR": str(self.data_dir),
            "WORKER_POLL_SEC": "0.2",
            "CORS_ORIGINS": "http://localhost:3000",
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
        })
        env.update(self.env_overrides)
        cmd = [BACKEND_PYTHON, "-m", "uvicorn", "app.main:app",
               "--host", "127.0.0.1", "--port", str(self.port)]
        kwargs: dict = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        self._log = open(self.log_path, "wb")
        self.proc = subprocess.Popen(cmd, cwd=str(BACKEND_DIR), env=env, stdin=subprocess.DEVNULL,
                                     stdout=self._log, stderr=subprocess.STDOUT, **kwargs)
        deadline = time.monotonic() + SERVER_START_TIMEOUT
        last = "no answer yet"
        while True:
            code = self.proc.poll()
            if code is not None:
                raise RuntimeError(
                    f"backend [{self.name}] exited with code {code} before answering /api/health\n"
                    f"command: {' '.join(cmd)} (cwd {BACKEND_DIR})\n--- server output ---\n{self.log_tail()}")
            try:
                r = httpx.get(self.base_url + "/api/health", timeout=2.0)
                if r.status_code == 200:
                    break
                last = f"HTTP {r.status_code}: {r.text[:300]}"
            except httpx.TransportError as exc:
                last = repr(exc)
            if time.monotonic() > deadline:
                self.stop()
                raise RuntimeError(
                    f"backend [{self.name}] did not answer GET /api/health within "
                    f"{SERVER_START_TIMEOUT:.0f} s (last: {last})\n--- server output ---\n{self.log_tail()}")
            time.sleep(0.25)
        self.client = httpx.Client(base_url=self.base_url, timeout=httpx.Timeout(60.0, connect=10.0))

    def health(self) -> dict:
        assert self.client is not None
        return json_body(self.client.get("/api/health"))

    def log_tail(self, max_chars: int = 8000) -> str:
        try:
            if self._log:
                self._log.flush()
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return "(no server output)"
        return text[-max_chars:] or "(no server output)"

    def stop(self) -> None:
        if self.client is not None:
            self.client.close()
            self.client = None
        proc = self.proc
        if proc is not None and proc.poll() is None:
            if os.name == "nt":  # kill the whole tree (worker threads may have ffmpeg children)
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    proc.kill()
                else:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                proc.wait(5)
        if self._log is not None:
            self._log.close()
            self._log = None


def _check_backend_present() -> None:
    if not (BACKEND_DIR / "app" / "main.py").exists():
        pytest.fail(f"backend not found: {BACKEND_DIR / 'app' / 'main.py'} does not exist "
                    "(set E2E_BACKEND_DIR)", pytrace=False)
    try:
        probe = subprocess.run([BACKEND_PYTHON, "-c", "import uvicorn, fastapi"],
                               capture_output=True, text=True, timeout=120)
        ok = probe.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    if not ok:
        venv_hint = ""
        for candidate in (BACKEND_DIR / ".venv" / "Scripts" / "python.exe",
                          BACKEND_DIR / ".venv" / "bin" / "python"):
            if candidate.exists():
                venv_hint = f" A backend virtualenv exists: set E2E_BACKEND_PYTHON={candidate} or run pytest with it."
        pytest.fail(f"{BACKEND_PYTHON} cannot import uvicorn/fastapi: install the backend requirements "
                    f"into it (python -m pip install -r backend/requirements.txt).{venv_hint}",
                    pytrace=False)


@pytest.fixture(scope="session")
def backend_factory(tmp_path_factory):
    """`backend_factory(**env)` -> a running BackendServer with DEFAULT_SERVER_ENV + env."""
    _check_backend_present()
    servers: dict = {}

    def get(**overrides) -> BackendServer:
        env = {**DEFAULT_SERVER_ENV, **{k: str(v) for k, v in overrides.items()}}
        key = tuple(sorted(env.items()))
        server = servers.get(key)
        if server is None:
            name = "default" if not overrides else "_".join(f"{k}-{v}" for k, v in sorted(overrides.items()))
            work = tmp_path_factory.mktemp("backend_" + re.sub(r"[^A-Za-z0-9_-]+", "_", name))
            server = BackendServer(name, env, work)
            try:
                server.start()
            except RuntimeError as exc:
                pytest.fail(str(exc), pytrace=False)
            servers[key] = server
        return server

    yield get
    for server in servers.values():
        server.stop()


@pytest.fixture(scope="session")
def backend(backend_factory) -> BackendServer:
    """The shared mock-mode server (MOCK_SOURCE_LANGUAGE=de, default limits)."""
    return backend_factory()


@pytest.fixture(scope="session")
def media() -> make_samples.Samples:
    """All sample media (generated once into tests/.cache/media). Skips without FFmpeg."""
    if not media_tools.have_ffmpeg():
        pytest.skip(media_tools.FFMPEG_MISSING_REASON)
    try:
        return make_samples.ensure_samples(MEDIA_DIR)
    except (RuntimeError, media_tools.FFmpegError) as exc:
        pytest.fail(f"could not generate the sample media: {exc}", pytrace=False)


@pytest.fixture(scope="session")
def text_media() -> make_samples.TextSamples:
    """The non-video files only (no FFmpeg needed)."""
    return make_samples.ensure_text_samples(MEDIA_DIR)


@dataclass
class DubRun:
    lang: str
    source: Path
    server: BackendServer
    run: Optional[JobRun] = None
    result_path: Optional[Path] = None
    transcript: Optional[dict] = None
    failure: Optional[str] = None

    @property
    def job(self) -> dict:
        self._raise_failure()
        assert self.run is not None
        return self.run.final

    def _raise_failure(self) -> None:
        if self.failure:
            pytest.fail(self.failure, pytrace=False)

    def require_completed(self) -> dict:
        job = self.job
        if job.get("status") != "completed":
            pytest.fail(
                f"{self.source.name} -> {self.lang}: job ended with status={job.get('status')} "
                f"stage={job.get('stage')} error={job.get('error')} message={job.get('message')!r}\n"
                f"--- backend output (tail) ---\n{self.server.log_tail()}", pytrace=False)
        assert self.result_path is not None and self.transcript is not None
        return job


@pytest.fixture(scope="session")
def dub_runs(backend, media, tmp_path_factory):
    """`dub_runs(lang, video="mp4"|"mov")` -> DubRun; each (lang, video) job runs once per session
    on the shared server, its result MP4 is downloaded and its transcript fetched."""
    cache: dict = {}
    out_dir = tmp_path_factory.mktemp("results")

    def get(lang: str, video: str = "mp4") -> DubRun:
        key = (lang, video)
        if key in cache:
            return cache[key]
        source = media.sample_mp4 if video == "mp4" else media.sample_mov
        entry = DubRun(lang, source, backend)
        cache[key] = entry
        client = backend.client
        assert client is not None
        try:
            entry.run = run_job(client, source, lang)
            job = entry.run.final
            if job.get("status") == "completed":
                assert job.get("result_url"), f"completed job has no result_url: {job}"
                assert job.get("transcript_url"), f"completed job has no transcript_url: {job}"
                entry.result_path = out_dir / f"{source.stem}_{video}_{lang}.mp4"
                download(client, job["result_url"], entry.result_path)
                r = client.get(job["transcript_url"])
                assert r.status_code == 200, f"GET {job['transcript_url']} -> {r.status_code}: {r.text[:500]}"
                entry.transcript = r.json()
        except (AssertionError, httpx.HTTPError) as exc:
            entry.failure = f"{source.name} -> {lang}: {exc}\n--- backend output (tail) ---\n{backend.log_tail()}"
        return entry

    return get
