"""Helpers for the API end-to-end tests: contract constants, upload / polling, error checks,
subtitle parsing and a raw-socket upload for the early 413 response."""
from __future__ import annotations

import json
import os
import re
import socket
import threading
import time
import unicodedata
import urllib.parse
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import httpx

# ---------------------------------------------------------------- contract constants
LANGS = ["ar", "fr", "ru", "es", "en"]

EXPECTED_LANGUAGES = [
    {"code": "ar", "name": "Arabic", "native": "العربية", "rtl": True},
    {"code": "fr", "name": "French", "native": "Français", "rtl": False},
    {"code": "ru", "name": "Russian", "native": "Русский", "rtl": False},
    {"code": "es", "name": "Spanish", "native": "Español", "rtl": False},
    {"code": "en", "name": "English", "native": "English", "rtl": False},
]

PROVIDER_KEYS = ("separation", "stt", "translation", "tts", "lipsync")

#: stage values in the order the pipeline goes through them
STAGE_ORDER = ["queued", "extracting_audio", "separating_audio", "transcribing", "translating",
               "generating_voice", "syncing_lips", "merging", "completed"]
TERMINAL_STATUSES = {"completed", "failed"}

#: mock translation of "Line N" per language (docs/API_CONTRACT.md, mock mode)
MOCK_TRANSLATIONS = {
    "ar": "هذا هو السطر رقم {n}.",
    "fr": "Ceci est la ligne {n}.",
    "ru": "Это строка номер {n}.",
    "es": "Esta es la línea {n}.",
    "en": "This is line {n}.",
}

#: mock "expand" step: a too-short line gets " " + filler appended until it fills its slot
MOCK_FILLERS = {"ar": "نعم", "fr": "oui", "ru": "да", "es": "sí", "en": "yes"}

#: ISO 639-2 tags accepted on the MP4 subtitle track (French has a B and a T code)
ISO639_2 = {"ar": {"ara"}, "fr": {"fra", "fre"}, "ru": {"rus"}, "es": {"spa"}, "en": {"eng"}}

RLM = "\u200f"
BIDI_CONTROLS = "\u200e\u200f\u061c\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"

OFFSET_LIMIT = 0.3  # success criterion: dubbed line starts/ends within 0.3 s of the original
JOB_TIMEOUT = float(os.environ.get("E2E_JOB_TIMEOUT", "180"))
POLL_INTERVAL = 0.5

CONTENT_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime", ".txt": "text/plain"}


def strip_bidi(text: str) -> str:
    return unicodedata.normalize("NFC", "".join(c for c in text if c not in BIDI_CONTROLS)).strip()


def mock_translation(lang: str, n: int) -> str:
    return MOCK_TRANSLATIONS[lang].format(n=n)


def matches_mock_translation(lang: str, n: int, text: str) -> bool:
    """Mock translation of line N, optionally followed by " <filler>" repeated (expand step)."""
    text = strip_bidi(text)
    want = mock_translation(lang, n)
    if not text.startswith(want):
        return False
    rest = text[len(want):]
    return re.fullmatch(r"(?:\s+" + re.escape(MOCK_FILLERS[lang]) + r")*\s*", rest) is not None


# ---------------------------------------------------------------- errors
def json_body(resp: Any) -> Any:
    try:
        return resp.json()
    except ValueError:
        raise AssertionError(
            f"HTTP {resp.status_code}: body is not JSON: {resp.text[:500]!r}") from None


def assert_error(resp: Any, status: int, code: str) -> dict:
    """Contract: every 4xx/5xx body is {"error": {"code": ..., "message": "..."}}."""
    body = json_body(resp)
    summary = f"HTTP {resp.status_code} {json.dumps(body, ensure_ascii=False)[:600]}"
    assert resp.status_code == status, f"expected HTTP {status} {code}, got {summary}"
    assert isinstance(body, dict) and isinstance(body.get("error"), dict), \
        f"error body must be {{'error': {{'code', 'message'}}}}, got {summary}"
    err = body["error"]
    assert err.get("code") == code, f"expected error.code {code}, got {summary}"
    assert isinstance(err.get("message"), str) and err["message"].strip(), \
        f"error.message must be a non-empty sentence, got {summary}"
    return err


def assert_job_failed(job: dict, code: str) -> dict:
    summary = json.dumps({k: job.get(k) for k in ("status", "stage", "error", "message")},
                         ensure_ascii=False)
    assert job.get("status") == "failed", f"expected the job to fail with {code}: {summary}"
    err = job.get("error")
    assert isinstance(err, dict), f"failed job must carry error {{code, message}}: {summary}"
    assert err.get("code") == code, f"expected job error {code}: {summary}"
    assert isinstance(err.get("message"), str) and err["message"].strip(), \
        f"job error message must be non-empty: {summary}"
    return err


# ---------------------------------------------------------------- upload and polling
def upload(client: httpx.Client, path: Path, target_language: Optional[str], *,
           consent: Optional[str] = "true", filename: Optional[str] = None,
           content_type: Optional[str] = None, extra: Optional[dict] = None,
           timeout: float = 120.0) -> httpx.Response:
    """POST /api/jobs. Pass None for target_language / consent to leave the field out."""
    data: dict = {}
    if target_language is not None:
        data["target_language"] = target_language
    if consent is not None:
        data["consent"] = consent
    data.update(extra or {})
    name = filename or path.name
    ctype = content_type or CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")
    with open(path, "rb") as fh:
        return client.post("/api/jobs", data=data, files={"file": (name, fh, ctype)},
                           timeout=timeout)


@dataclass
class Observation:
    t: float
    status: str
    stage: str
    progress: Any
    message: Optional[str]


@dataclass
class JobRun:
    job_id: str
    created: dict
    final: dict
    observations: list = field(default_factory=list)
    elapsed: float = 0.0
    not_ready: Optional[httpx.Response] = None  # GET /result right after the upload


class JobTimeout(AssertionError):
    pass


def run_job(client: httpx.Client, path: Path, lang: str, *, timeout: float = JOB_TIMEOUT,
            poll: float = POLL_INTERVAL, extra: Optional[dict] = None) -> JobRun:
    """Upload, then poll GET /api/jobs/{id} every `poll` s until completed/failed,
    recording every observed status / stage / progress."""
    started = time.monotonic()
    resp = upload(client, path, lang, extra=extra)
    assert resp.status_code == 201, \
        f"upload of {path.name} ({lang}) should return 201, got {resp.status_code}: {resp.text[:800]}"
    created = json_body(resp)
    job_id = created.get("id")
    assert job_id, f"201 body has no job id: {created}"
    observations = [Observation(0.0, created.get("status"), created.get("stage"),
                                created.get("progress"), created.get("message"))]
    job = created
    not_ready = None
    if created.get("status") != "completed":
        not_ready = client.get(f"/api/jobs/{job_id}/result")
    deadline = started + timeout
    while True:
        r = client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200, f"GET /api/jobs/{job_id} -> {r.status_code}: {r.text[:500]}"
        job = r.json()
        observations.append(Observation(round(time.monotonic() - started, 2), job.get("status"),
                                        job.get("stage"), job.get("progress"), job.get("message")))
        if job.get("status") in TERMINAL_STATUSES:
            break
        if time.monotonic() > deadline:
            raise JobTimeout(
                f"job {job_id} ({path.name} -> {lang}) not finished after {timeout:.0f} s; last state: "
                f"status={job.get('status')} stage={job.get('stage')} progress={job.get('progress')} "
                f"message={job.get('message')!r}")
        time.sleep(poll)
    return JobRun(job_id, created, job, observations, time.monotonic() - started, not_ready)


def download(client: httpx.Client, url: str, dest: Path, params: Optional[dict] = None) -> httpx.Response:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with client.stream("GET", url, params=params, timeout=120.0) as resp:
        if resp.status_code != 200:
            resp.read()
            raise AssertionError(f"GET {url} -> {resp.status_code}: {resp.text[:500]}")
        with open(dest, "wb") as fh:
            for chunk in resp.iter_bytes(1 << 16):
                fh.write(chunk)
    return resp


def content_disposition_filename(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    m = re.search(r"filename\*\s*=\s*[\w-]+''([^;]+)", value, re.I)
    if m:
        return urllib.parse.unquote(m.group(1).strip().strip('"'))
    m = re.search(r'filename\s*=\s*"([^"]*)"', value, re.I) or re.search(r"filename\s*=\s*([^;]+)", value, re.I)
    return m.group(1).strip() if m else None


# ---------------------------------------------------------------- subtitles
def _blocks(text: str) -> list:
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    return [b for b in re.split(r"\n[ \t]*\n", text.strip()) if b.strip()]


def parse_vtt(text: str) -> list:
    """List of cues, each a list of its text lines (timing and identifier lines removed)."""
    blocks = _blocks(text)
    assert blocks and blocks[0].startswith("WEBVTT"), f"VTT must start with WEBVTT: {text[:80]!r}"
    cues = []
    for block in blocks[1:]:
        lines = block.split("\n")
        if lines[0].startswith(("NOTE", "STYLE", "REGION")):
            continue
        idx = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if idx is not None:
            cues.append(lines[idx + 1:])
    return cues


def parse_srt(text: str) -> list:
    cues = []
    for block in _blocks(text):
        lines = block.split("\n")
        idx = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if idx is not None:
            cues.append(lines[idx + 1:])
    return cues


# ---------------------------------------------------------------- raw upload (early 413)
@dataclass
class RawResponse:
    status_code: int
    headers: dict
    content: bytes

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text)


def _parse_raw(data: bytes, final: bool = False) -> Optional[RawResponse]:
    """The response once it is complete; with final=True (connection closed) whatever arrived."""
    head, sep, body = data.partition(b"\r\n\r\n")
    if not sep:
        return None
    lines = head.decode("iso-8859-1").split("\r\n")
    parts = lines[0].split(" ", 2)
    if len(parts) < 2 or not parts[1].isdigit():
        return None
    headers = {}
    for line in lines[1:]:
        k, _, v = line.partition(":")
        headers[k.strip().lower()] = v.strip()
    if headers.get("transfer-encoding", "").lower() == "chunked":
        out, rest = bytearray(), body
        while True:
            size_line, sep, rest = rest.partition(b"\r\n")
            if not sep:
                return None
            size = int(size_line.split(b";")[0] or b"0", 16)
            if size == 0:
                break
            if len(rest) < size + 2:
                return None
            out += rest[:size]
            rest = rest[size + 2:]
        body = bytes(out)
    elif "content-length" in headers:
        n = int(headers["content-length"])
        if len(body) < n:
            return None
        body = body[:n]
    elif not final:
        return None  # body delimited by the connection close
    return RawResponse(int(parts[1]), headers, bytes(body))


def raw_multipart_post(base_url: str, path: str, fields: dict, file_path: Path, *,
                       filename: Optional[str] = None, content_type: str = "video/mp4",
                       timeout: float = 60.0, attempts: int = 3) -> RawResponse:
    """multipart POST that reads the response while the body is still being sent.

    A server that rejects an upload early (413 after reading past the limit) closes the
    connection with unread data, which resets it. Clients that only read after sending
    everything (httpx, requests) then often lose the response, especially on Windows, so the
    response is read concurrently here."""
    u = urllib.parse.urlsplit(base_url)
    host, port = u.hostname or "127.0.0.1", u.port or 80
    name = filename or file_path.name
    last_error: Optional[BaseException] = None
    for _ in range(attempts):
        boundary = "e2e" + uuid.uuid4().hex
        head = b"".join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
            for k, v in fields.items())
        head += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                 f"Content-Type: {content_type}\r\n\r\n").encode()
        tail = f"\r\n--{boundary}--\r\n".encode()
        length = len(head) + file_path.stat().st_size + len(tail)
        request = (f"POST {path} HTTP/1.1\r\nHost: {host}:{port}\r\nAccept: application/json\r\n"
                   f"Content-Type: multipart/form-data; boundary={boundary}\r\n"
                   f"Content-Length: {length}\r\nConnection: close\r\n\r\n").encode()
        sock = socket.create_connection((host, port), timeout=timeout)

        def send() -> None:
            try:
                sock.sendall(request + head)
                with open(file_path, "rb") as fh:
                    while True:
                        chunk = fh.read(1 << 16)
                        if not chunk:
                            break
                        sock.sendall(chunk)
                sock.sendall(tail)
            except OSError:
                pass  # the server stopped reading: expected for an early rejection

        sender = threading.Thread(target=send, daemon=True)
        sender.start()
        data = bytearray()
        parsed = None
        try:
            while parsed is None:
                try:
                    chunk = sock.recv(1 << 16)
                except OSError as exc:  # reset after (or before) the response arrived
                    last_error = exc
                    break
                if not chunk:
                    break
                data += chunk
                parsed = _parse_raw(bytes(data))
        finally:
            try:
                sock.close()
            except OSError:
                pass
            sender.join(5)
        parsed = parsed or _parse_raw(bytes(data), final=True)
        if parsed is not None:
            return parsed
        time.sleep(0.5)
    raise AssertionError(f"no HTTP response to the upload after {attempts} attempts "
                         f"(last socket error: {last_error!r})")
