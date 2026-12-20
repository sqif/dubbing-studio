"""Running community models on Replicate with a deadline and retries.

Both models we use (``bytedance/latentsync``, ``ryan5453/demucs``) are community models, so
they must be run by version: the latest version is resolved once per job with
``client.models.get(name).latest_version.id``. ``replicate.run`` has no overall timeout and the
client does not retry POSTs, so this module creates the prediction itself
(``client.predictions.create``), retries 429/5xx/network errors, polls with a deadline, cancels
on timeout and downloads the outputs right away (Replicate deletes them after an hour).
"""
from __future__ import annotations

import base64
import contextlib
import logging
import time
from pathlib import Path
from typing import Any, Callable

import httpx

from ..errors import DubbingError

log = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # Replicate Files API limit per file
TERMINAL = {"succeeded", "failed", "canceled"}


def _status_of(exc: Exception) -> int | None:
    status = getattr(exc, "status", None)
    if isinstance(status, int):
        return status
    response = getattr(exc, "response", None)
    return getattr(response, "status_code", None)


class ReplicateRunner:
    def __init__(self, api_token: str, *, poll_sec: float = 2.0) -> None:
        from replicate.client import Client  # lazy: keep mock mode free of the dependency

        self.client = Client(api_token=api_token,
                             timeout=httpx.Timeout(300.0, connect=30.0, read=120.0, write=300.0))
        self.poll_sec = poll_sec
        self._versions: dict[str, str] = {}

    # --- versions ----------------------------------------------------------------------
    def resolve_version(self, model_ref: str) -> str:
        """Version id for ``owner/name`` (latest) or ``owner/name:version`` (as given)."""
        if ":" in model_ref:
            return model_ref.split(":", 1)[1]
        if model_ref in self._versions:
            return self._versions[model_ref]
        model = self._call(lambda: self.client.models.get(model_ref), f"looking up {model_ref}")
        latest = getattr(model, "latest_version", None)
        version_id = getattr(latest, "id", None)
        if not version_id:
            raise DubbingError("PROVIDER_ERROR",
                               f"Replicate model {model_ref} has no published version to run.")
        self._versions[model_ref] = version_id
        log.info("Replicate %s -> version %s", model_ref, version_id)
        return version_id

    # --- calls -------------------------------------------------------------------------
    def _call(self, fn: Callable[[], Any], what: str, attempts: int = 4) -> Any:
        """Call ``fn``, retrying network errors, 429 and 5xx; map the rest to DubbingError."""
        from replicate.exceptions import ReplicateError

        last = ""
        for attempt in range(1, attempts + 1):
            try:
                return fn()
            except DubbingError:
                raise
            except httpx.TransportError as exc:
                last = f"network error: {exc.__class__.__name__}"
            except (ReplicateError, httpx.HTTPStatusError) as exc:
                status = _status_of(exc)
                if status in (401, 403):
                    raise DubbingError(
                        "MISSING_API_KEY",
                        f"Replicate rejected REPLICATE_API_TOKEN (HTTP {status}). Check the token "
                        "in backend/.env.",
                    ) from exc
                if status == 413:
                    raise DubbingError(
                        "PROVIDER_ERROR", f"Replicate: {what} failed: the file is too large to upload."
                    ) from exc
                if status is not None and status != 429 and status < 500:
                    raise DubbingError("PROVIDER_ERROR",
                                       f"Replicate: {what} failed (HTTP {status}): {exc}") from exc
                last = f"{type(exc).__name__}: {exc}"
            log.warning("Replicate %s: %s (attempt %d/%d)", what, last, attempt, attempts)
            if attempt < attempts:
                time.sleep(min(30.0, 2.0 ** attempt))
        raise DubbingError("PROVIDER_ERROR", f"Replicate: {what} failed after {attempts} attempts ({last}).")

    def run(self, model_ref: str, make_input: Callable[[contextlib.ExitStack], dict], *,
            what: str, timeout_sec: float = 900.0) -> Any:
        """Create a prediction (inputs may hold open files), wait for it, return its raw output."""
        version = self.resolve_version(model_ref)

        def create():
            with contextlib.ExitStack() as stack:
                inputs = make_input(stack)
                return self.client.predictions.create(version=version, input=inputs)

        prediction = self._call(create, f"starting {what}")
        deadline = time.monotonic() + timeout_sec
        while prediction.status not in TERMINAL:
            if time.monotonic() > deadline:
                with contextlib.suppress(Exception):
                    prediction.cancel()
                raise DubbingError(
                    "PROVIDER_ERROR",
                    f"Replicate: {what} did not finish within {int(timeout_sec // 60)} minutes.",
                )
            time.sleep(self.poll_sec)
            self._call(prediction.reload, f"checking {what}")
        if prediction.status != "succeeded":
            error = (prediction.error or prediction.status or "unknown error")
            log.error("Replicate %s %s: %s\n%s", what, prediction.status, error, prediction.logs or "")
            raise DubbingError("PROVIDER_ERROR", f"Replicate: {what} {prediction.status}: {str(error)[:300]}")
        return prediction.output

    # --- outputs -----------------------------------------------------------------------
    def download(self, item: Any, dest: Path, what: str) -> Path:
        """Save one output (URL string, data: URL or FileOutput) to ``dest``."""
        if isinstance(item, (list, tuple)):
            item = item[0] if item else None
        if item is None:
            raise DubbingError("PROVIDER_ERROR", f"Replicate: {what} returned no file.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if hasattr(item, "read") and not isinstance(item, str):
            dest.write_bytes(item.read())
            return dest
        url = str(item)
        if url.startswith("data:"):
            dest.write_bytes(base64.b64decode(url.split(",", 1)[1]))
            return dest

        def fetch():
            with httpx.stream("GET", url, timeout=httpx.Timeout(300.0, connect=30.0),
                              follow_redirects=True) as resp:
                resp.raise_for_status()
                with open(dest, "wb") as fh:
                    for chunk in resp.iter_bytes():
                        fh.write(chunk)
            return dest

        return self._call(fetch, f"downloading the {what} result")


def check_upload_size(path: Path, what: str) -> None:
    size = path.stat().st_size
    if size > MAX_UPLOAD_BYTES:
        raise DubbingError(
            "PROVIDER_ERROR",
            f"Replicate: the {what} file is {size / 1e6:.0f} MB, over the 100 MiB upload limit.",
        )
