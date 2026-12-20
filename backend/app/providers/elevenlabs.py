"""ElevenLabs REST client (httpx) shared by speech-to-text and text-to-speech.

Endpoints used (checked against elevenlabs.io/docs, see docs/PROVIDER_NOTES.md):
  POST   /v1/speech-to-text                multipart: model_id, file, diarize, timestamps_granularity
  POST   /v1/voices/add                    multipart: name, files, remove_background_noise, description
  POST   /v1/text-to-speech/{voice_id}     JSON: text, model_id, language_code, voice_settings{..., speed}
  DELETE /v1/voices/{voice_id}
  GET    /v2/voices                        list the account's voices
Auth header: ``xi-api-key``.
"""
from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from ..errors import DubbingError

log = logging.getLogger(__name__)

RETRY_STATUSES = {408, 409, 429, 500, 502, 503, 504}


def _detail(resp: httpx.Response) -> str:
    try:
        data = resp.json()
    except ValueError:
        return resp.text[:300]
    detail = data.get("detail", data) if isinstance(data, dict) else data
    if isinstance(detail, dict):
        return str(detail.get("message") or detail.get("status") or detail)[:300]
    if isinstance(detail, list) and detail:
        first = detail[0]
        if isinstance(first, dict):
            return str(first.get("msg") or first)[:300]
    return str(detail)[:300]


def _status_code(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        detail = data.get("detail") if isinstance(data, dict) else None
        if isinstance(detail, dict):
            return str(detail.get("status") or "")
    except ValueError:
        pass
    return ""


class ElevenLabsClient:
    def __init__(self, api_key: str, base_url: str = "https://api.elevenlabs.io",
                 timeout: float = 600.0, max_attempts: int = 4) -> None:
        self.max_attempts = max_attempts
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"xi-api-key": api_key},
            timeout=httpx.Timeout(timeout, connect=30.0),
        )

    def close(self) -> None:
        self._client.close()

    def request(self, method: str, path: str, *, what: str, attempts: int | None = None,
                **kwargs: Any) -> httpx.Response:
        """Send a request, retrying network errors, 429 and 5xx with backoff."""
        attempts = attempts or self.max_attempts
        last_error = ""
        for attempt in range(1, attempts + 1):
            wait = min(30.0, 2.0 ** attempt)
            try:
                resp = self._client.request(method, path, **kwargs)
            except httpx.TransportError as exc:
                last_error = f"network error: {exc.__class__.__name__}"
                log.warning("ElevenLabs %s: %s (attempt %d/%d)", what, last_error, attempt, attempts)
            else:
                if resp.status_code < 400:
                    return resp
                detail = _detail(resp)
                if resp.status_code == 401 and _status_code(resp) in ("", "invalid_api_key",
                                                                     "needs_authorization"):
                    raise DubbingError(
                        "MISSING_API_KEY",
                        f"ElevenLabs rejected ELEVENLABS_API_KEY ({detail}). Check the key in backend/.env.",
                    )
                if resp.status_code not in RETRY_STATUSES:
                    raise DubbingError(
                        "PROVIDER_ERROR",
                        f"ElevenLabs {what} failed (HTTP {resp.status_code}): {detail}",
                    )
                last_error = f"HTTP {resp.status_code}: {detail}"
                log.warning("ElevenLabs %s: %s (attempt %d/%d)", what, last_error, attempt, attempts)
                try:
                    wait = min(30.0, max(wait, float(resp.headers.get("retry-after", 0))))
                except ValueError:
                    pass
            if attempt < attempts:
                time.sleep(wait)
        raise DubbingError(
            "PROVIDER_ERROR", f"ElevenLabs {what} failed after {attempts} attempts ({last_error})."
        )
