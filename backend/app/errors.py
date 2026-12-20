"""The one exception type the pipeline and API raise for expected failures."""
from __future__ import annotations

# HTTP status used when the error is returned from an endpoint. Job-time errors are stored
# on the job instead (status "failed"), so their status here matters only if raised in a request.
DEFAULT_HTTP_STATUS: dict[str, int] = {
    "UNSUPPORTED_FILE": 415,
    "FILE_TOO_LARGE": 413,
    "VIDEO_TOO_LONG": 422,
    "NO_AUDIO_TRACK": 422,
    "UNSUPPORTED_LANGUAGE": 422,
    "CONSENT_REQUIRED": 422,
    "JOB_NOT_FOUND": 404,
    "RESULT_NOT_READY": 409,
    "NO_SPEECH": 422,
    "SAME_LANGUAGE": 422,
    "MISSING_API_KEY": 500,
    "PROVIDER_ERROR": 502,
    "INTERNAL_ERROR": 500,
    # Not in the contract's table; used for malformed requests and unknown routes only.
    "INVALID_REQUEST": 422,
    "NOT_FOUND": 404,
    "METHOD_NOT_ALLOWED": 405,
}


class DubbingError(Exception):
    """An error with a machine code (see docs/API_CONTRACT.md) and a sentence for the user."""

    def __init__(self, code: str, message: str, http_status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status or DEFAULT_HTTP_STATUS.get(code, 500)

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"DubbingError({self.code!r}, {self.message!r})"


def brief_message(message: str, limit: int = 110) -> str:
    """A provider error trimmed for people: first line, no command dumps, at most ``limit`` chars."""
    import re

    text = (message or "").strip().splitlines()[0] if message else ""
    text = re.split(r":\s*(?:Command\s|Traceback|ReplicateError Details)", text)[0].strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text
