"""FastAPI app: upload + job API (docs/API_CONTRACT.md). Run: python -m uvicorn app.main:app --port 8000"""
from __future__ import annotations

import json
import logging
import re
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from python_multipart.exceptions import FormParserError
from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import ClientDisconnect

from . import __version__, media
from .config import get_settings
from .errors import DubbingError
from .languages import LANGUAGES, TARGET_CODES
from .queue import get_store
from .schemas import Job, Language, job_public

log = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {".mp4", ".mov"}
JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")
FIELD_LIMIT = 64 * 1024
DRAIN_LIMIT = 64 * 1024 * 1024  # read (and discard) at most this much after rejecting an upload
MEDIA_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime"}


# --- app, lifespan, middleware ------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    from .worker import configure_logging, start_embedded_worker

    settings = get_settings()
    configure_logging(settings.log_level)
    store = get_store(settings)
    embedded = start_embedded_worker(settings, store) if settings.embedded_worker else None
    log.info("API ready (mock=%s, embedded worker=%s, data=%s)", settings.dubbing_mock,
             bool(embedded), settings.data_path)
    try:
        yield
    finally:
        if embedded is not None:
            embedded.stop(timeout=5.0)


app = FastAPI(title="Video dubbing API", version=__version__, lifespan=lifespan)


class CatchAllMiddleware:
    """Turns unexpected exceptions into the JSON error shape *inside* CORS, so the browser can
    read the message (Starlette's own 500 handler runs outside every middleware)."""

    def __init__(self, asgi_app) -> None:
        self.app = asgi_app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def send_wrapper(message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:  # noqa: BLE001
            log.exception("unhandled error on %s %s", scope.get("method"), scope.get("path"))
            if started:
                raise
            response = JSONResponse(
                {"error": {"code": "INTERNAL_ERROR", "message": "Something went wrong on the server."}},
                status_code=500,
            )
            await response(scope, receive, send)


app.add_middleware(CatchAllMiddleware)
app.add_middleware(  # added last = outermost, so every response (errors included) gets CORS headers
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "Content-Range", "Accept-Ranges", "Content-Length"],
)


def _error(code: str, message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


@app.exception_handler(DubbingError)
async def _dubbing_error(request: Request, exc: DubbingError) -> JSONResponse:
    return _error(exc.code, exc.message, exc.http_status)


@app.exception_handler(StarletteHTTPException)
async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, "INVALID_REQUEST")
    message = exc.detail if isinstance(exc.detail, str) else "Request failed."
    if exc.status_code == 404:
        message = "Not found."
    return _error(code, message, exc.status_code)


@app.exception_handler(RequestValidationError)
async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    return _error("INVALID_REQUEST", "The request is not valid.", 422)


# --- helpers ------------------------------------------------------------------------------
def _clean_filename(name: str) -> str:
    name = name.replace("\\", "/").split("/")[-1].strip()
    name = "".join(ch for ch in name if ch >= " " and ch not in '"\x7f')
    return name[:200] or "video.mp4"


def _content_disposition(filename: str) -> str:
    """``attachment; filename="<name>"`` (contract); names that are not plain ASCII also get an
    RFC 6266 ``filename*`` with the UTF-8 name, after an ASCII fallback."""
    safe = "".join(ch for ch in filename if ch >= " " and ch not in '"\\\x7f')
    if safe.isascii():
        return f'attachment; filename="{safe}"'
    fallback = "".join(ch if ch.isascii() else "_" for ch in safe)
    return f"attachment; filename=\"{fallback}\"; filename*=utf-8''{quote(safe, safe='')}"


def _bool_field(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"true", "1", "yes", "on"}


def _job_or_404(job_id: str) -> dict[str, Any]:
    job = get_store().get(job_id) if JOB_ID_RE.fullmatch(job_id or "") else None
    if job is None:
        raise DubbingError("JOB_NOT_FOUND", "No job with this id exists.")
    return job


def _job_dir(job_id: str) -> Path:
    return get_settings().jobs_dir / job_id


def _download_stem(job: dict[str, Any]) -> str:
    return f"{Path(job['filename']).stem or 'video'}_{job['target_language']}"


def _too_large_message(limit_bytes: int) -> str:
    return f"The file is larger than {limit_bytes // (1024 * 1024)} MB. Upload a smaller or shorter video."


async def _drain(stream, max_bytes: int) -> None:
    """Read and discard the rest of a rejected upload (up to ``max_bytes``) so the client gets
    the error response instead of a connection reset."""
    total = 0
    try:
        async for chunk in stream:
            total += len(chunk)
            if total > max_bytes:
                break
    except (ClientDisconnect, RuntimeError):
        pass


class _UploadReceiver:
    """Streams a multipart body: the ``file`` part goes straight to disk (counting bytes and
    stopping past the limit); small text fields are kept in memory."""

    def __init__(self, job_dir: Path, limit: int) -> None:
        self.job_dir = job_dir
        self.limit = limit
        self.fields: dict[str, str] = {}
        self.file_path: Path | None = None
        self.filename: str | None = None
        self.file_bytes = 0
        self.saw_file_field = False
        self._fh = None
        self._headers: dict[bytes, bytes] = {}
        self._hfield = b""
        self._hvalue = b""
        self._kind = "skip"
        self._name = ""
        self._buf = bytearray()

    def callbacks(self) -> dict:
        return {
            "on_part_begin": self.on_part_begin,
            "on_part_data": self.on_part_data,
            "on_part_end": self.on_part_end,
            "on_header_field": self.on_header_field,
            "on_header_value": self.on_header_value,
            "on_header_end": self.on_header_end,
            "on_headers_finished": self.on_headers_finished,
        }

    def on_part_begin(self) -> None:
        self._headers, self._hfield, self._hvalue = {}, b"", b""
        self._kind, self._name, self._buf = "skip", "", bytearray()

    def on_header_field(self, data: bytes, start: int, end: int) -> None:
        self._hfield += data[start:end]

    def on_header_value(self, data: bytes, start: int, end: int) -> None:
        self._hvalue += data[start:end]

    def on_header_end(self) -> None:
        self._headers[self._hfield.strip().lower()] = self._hvalue.strip()
        self._hfield, self._hvalue = b"", b""

    def on_headers_finished(self) -> None:
        _, params = parse_options_header(self._headers.get(b"content-disposition", b""))
        name = params.get(b"name", b"").decode("utf-8", errors="replace")
        filename = params.get(b"filename")
        self._name = name
        if name == "file":
            self.saw_file_field = True
            if filename and self.file_path is None:
                clean = _clean_filename(filename.decode("utf-8", errors="replace"))
                ext = Path(clean).suffix.lower()
                if ext not in ALLOWED_EXTENSIONS:
                    raise DubbingError(
                        "UNSUPPORTED_FILE",
                        f"“{clean}” is not a supported video. Upload an MP4 or MOV file.",
                    )
                self.filename = clean
                self.file_path = self.job_dir / f"input{ext}"
                self._fh = open(self.file_path, "wb")
                self._kind = "file"
        elif filename is None and name:
            self._kind = "field"

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        chunk = data[start:end]
        if self._kind == "file":
            self.file_bytes += len(chunk)
            if self.file_bytes > self.limit:
                raise DubbingError("FILE_TOO_LARGE", _too_large_message(self.limit))
            self._fh.write(chunk)
        elif self._kind == "field":
            if len(self._buf) + len(chunk) > FIELD_LIMIT:
                raise DubbingError("INVALID_REQUEST", f"The form field '{self._name}' is too long.")
            self._buf += chunk

    def on_part_end(self) -> None:
        if self._kind == "file":
            self.close()
        elif self._kind == "field":
            self.fields.setdefault(self._name, self._buf.decode("utf-8", errors="replace"))
        self._kind = "skip"

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None


# --- routes -------------------------------------------------------------------------------
@app.get("/api/health")
async def health() -> dict[str, Any]:
    settings = get_settings()
    return {
        "status": "ok",
        "mock": settings.dubbing_mock,
        "providers": settings.providers(),
        "limits": {"max_upload_mb": _number(settings.max_upload_mb),
                   "max_duration_sec": _number(settings.max_duration_sec)},
    }


def _number(value: float) -> float | int:
    return int(value) if float(value).is_integer() else value


@app.get("/api/languages", response_model=list[Language])
async def languages() -> list[dict]:
    return LANGUAGES


@app.post("/api/jobs", status_code=201, response_model=Job,
          responses={413: {}, 415: {}, 422: {}})
async def create_job(request: Request) -> JSONResponse:
    settings = get_settings()
    store = get_store(settings)
    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" not in content_type.lower():
        raise DubbingError("UNSUPPORTED_FILE",
                           "Send the video as multipart/form-data with a 'file' field.", 415)
    _, params = parse_options_header(content_type)
    boundary = params.get(b"boundary")
    if not boundary:
        raise DubbingError("INVALID_REQUEST", "The upload is missing its multipart boundary.")

    limit = settings.max_upload_bytes
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > limit + 1024 * 1024:
        await _drain(request.stream(), DRAIN_LIMIT)
        raise DubbingError("FILE_TOO_LARGE", _too_large_message(limit))

    job_id = uuid.uuid4().hex
    job_dir = settings.jobs_dir / job_id
    job_dir.mkdir(parents=True, exist_ok=False)
    receiver = _UploadReceiver(job_dir, limit)
    try:
        parser = MultipartParser(boundary, receiver.callbacks())
        stream = request.stream()
        try:
            async for chunk in stream:
                parser.write(chunk)
            parser.finalize()
        except DubbingError:
            receiver.close()
            await _drain(stream, DRAIN_LIMIT)
            raise
        except FormParserError as exc:
            raise DubbingError("INVALID_REQUEST", "The upload could not be read. Please try again.") from exc
        except ClientDisconnect as exc:
            raise DubbingError("INVALID_REQUEST", "The upload was interrupted.") from exc
        finally:
            receiver.close()

        if receiver.file_path is None:
            raise DubbingError("UNSUPPORTED_FILE", "No video file was uploaded. Choose an MP4 or MOV file.")
        if receiver.file_bytes == 0:
            raise DubbingError("UNSUPPORTED_FILE", "The uploaded file is empty.")
        target = receiver.fields.get("target_language", "").strip().lower()
        if target not in TARGET_CODES:
            names = ", ".join(f"{lang['name']} ({lang['code']})" for lang in LANGUAGES)
            raise DubbingError("UNSUPPORTED_LANGUAGE", f"Choose a target language: {names}.")
        if receiver.fields.get("consent", "").strip().lower() != "true":
            raise DubbingError(
                "CONSENT_REQUIRED",
                "Please confirm that you have the right to use the voice and face of the people in this video.",
            )
        subtitles = _bool_field(receiver.fields.get("subtitles"), True)
        burn = _bool_field(receiver.fields.get("burn_subtitles"), False)

        info = await run_in_threadpool(media.probe, receiver.file_path)
        if not info.has_video:
            raise DubbingError("UNSUPPORTED_FILE",
                               "This file has no video picture. Upload an MP4 or MOV video.")
        if not info.has_audio:
            raise DubbingError("NO_AUDIO_TRACK",
                               "This video has no audio track, so there is no speech to translate.")
        if info.duration <= 0:
            raise DubbingError("UNSUPPORTED_FILE", "The length of this video could not be read.")
        if info.duration > settings.max_duration_sec + 0.5:
            raise DubbingError(
                "VIDEO_TOO_LONG",
                f"The video is {info.duration / 60:.1f} minutes long; the limit is "
                f"{settings.max_duration_sec / 60:g} minutes ({settings.max_duration_sec:g} s).",
            )
        job = store.create_job(
            job_id=job_id, filename=receiver.filename or "video.mp4",
            input_name=receiver.file_path.name, target_language=target, subtitles=subtitles,
            burn_subtitles=burn, duration_sec=round(info.duration, 3), width=info.width,
            height=info.height, fps=round(info.fps, 4), fps_str=info.fps_str,
            video_codec=info.video_codec,
        )
    except BaseException as exc:
        receiver.close()
        shutil.rmtree(job_dir, ignore_errors=True)
        if isinstance(exc, (DubbingError, KeyboardInterrupt, SystemExit)) or not isinstance(exc, Exception):
            raise
        log.exception("upload failed")
        raise DubbingError("INTERNAL_ERROR", "The upload could not be saved on the server.") from exc
    log.info("job %s queued: %s -> %s (%.1fs, %dx%d)", job_id, job["filename"], target,
             info.duration, info.width, info.height)
    return JSONResponse(job_public(job), status_code=201)


@app.get("/api/jobs/{job_id}", response_model=Job)
async def get_job(job_id: str) -> dict[str, Any]:
    return job_public(_job_or_404(job_id))


@app.api_route("/api/jobs/{job_id}/original", methods=["GET", "HEAD"])
async def get_original(job_id: str, download: int = 0) -> FileResponse:
    job = _job_or_404(job_id)
    path = _job_dir(job_id) / job["input_name"]
    if not path.exists():
        raise DubbingError("JOB_NOT_FOUND", "The original video of this job is no longer available.")
    media_type = MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")
    if download:
        name = f"{_download_stem(job)}{path.suffix.lower()}"
        return FileResponse(path, media_type=media_type,
                            headers={"Content-Disposition": _content_disposition(name)})
    return FileResponse(path, media_type=media_type)


def _ready_file(job: dict[str, Any], name: str) -> Path:
    path = _job_dir(job["id"]) / name
    if job["status"] != "completed" or not path.exists():
        raise DubbingError("RESULT_NOT_READY", "The dubbed video is not ready yet.")
    return path


@app.api_route("/api/jobs/{job_id}/result", methods=["GET", "HEAD"])
async def get_result(job_id: str, download: int = 0) -> FileResponse:
    job = _job_or_404(job_id)
    path = _ready_file(job, "result.mp4")
    if download:
        return FileResponse(path, media_type="video/mp4",
                            headers={"Content-Disposition": _content_disposition(f"{_download_stem(job)}.mp4")})
    return FileResponse(path, media_type="video/mp4")


def _subtitle_response(job_id: str, ext: str, media_type: str, download: int) -> Response:
    job = _job_or_404(job_id)
    path = _ready_file(job, f"subtitles.{ext}")
    headers = {"Content-Disposition": _content_disposition(f"{_download_stem(job)}.{ext}")} if download else {}
    return Response(content=path.read_bytes(), media_type=media_type, headers=headers)


@app.get("/api/jobs/{job_id}/subtitles.vtt")
async def get_vtt(job_id: str, download: int = 0) -> Response:
    return _subtitle_response(job_id, "vtt", "text/vtt; charset=utf-8", download)


@app.get("/api/jobs/{job_id}/subtitles.srt")
async def get_srt(job_id: str, download: int = 0) -> Response:
    return _subtitle_response(job_id, "srt", "application/x-subrip; charset=utf-8", download)


@app.get("/api/jobs/{job_id}/transcript")
async def get_transcript(job_id: str) -> JSONResponse:
    job = _job_or_404(job_id)
    path = _job_dir(job_id) / "transcript.json"
    if not path.exists():
        raise DubbingError("RESULT_NOT_READY", "The transcript is not ready yet.")
    return JSONResponse(json.loads(path.read_text(encoding="utf-8")))
