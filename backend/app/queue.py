"""SQLite job store and queue (``DATA_DIR/jobs.db``).

Safe across threads and processes: every call opens its own connection, the database runs in
WAL mode, and claiming a job happens inside ``BEGIN IMMEDIATE`` (one writer at a time), so two
workers can never claim the same job.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .progress import overall_progress

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    seq             INTEGER PRIMARY KEY AUTOINCREMENT,
    id              TEXT NOT NULL UNIQUE,
    status          TEXT NOT NULL,
    stage           TEXT NOT NULL,
    progress        REAL NOT NULL DEFAULT 0,
    stage_progress  REAL NOT NULL DEFAULT 0,
    message         TEXT NOT NULL DEFAULT '',
    filename        TEXT NOT NULL,
    input_name      TEXT NOT NULL,
    target_language TEXT NOT NULL,
    source_language TEXT,
    subtitles       INTEGER NOT NULL DEFAULT 1,
    burn_subtitles  INTEGER NOT NULL DEFAULT 0,
    duration_sec    REAL,
    width           INTEGER,
    height          INTEGER,
    fps             REAL,
    fps_str         TEXT,
    video_codec     TEXT,
    speakers        INTEGER,
    warnings        TEXT NOT NULL DEFAULT '[]',
    error_code      TEXT,
    error_message   TEXT,
    metrics         TEXT,
    worker_id       TEXT,
    heartbeat_at    REAL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    started_at      TEXT,
    finished_at     TEXT
);
CREATE INDEX IF NOT EXISTS jobs_status_seq ON jobs (status, seq);
"""

# Columns that update_fields() may set.
_UPDATABLE = {
    "message", "source_language", "speakers", "duration_sec", "width", "height", "fps",
    "fps_str", "video_codec", "metrics", "warnings",
}
_JSON_COLUMNS = {"warnings", "metrics"}

INTERRUPTED_MESSAGE = (
    "Processing was interrupted because the worker stopped (for example the server restarted). "
    "Please upload the video again."
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class JobStore:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
        finally:
            conn.close()

    # --- plumbing ------------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path), timeout=30.0, isolation_level=None, check_same_thread=False
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """A write transaction that takes the database write lock up front."""
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()

    @staticmethod
    def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        job = dict(row)
        job["warnings"] = json.loads(job.get("warnings") or "[]")
        job["metrics"] = json.loads(job["metrics"]) if job.get("metrics") else None
        job["subtitles"] = bool(job.get("subtitles"))
        job["burn_subtitles"] = bool(job.get("burn_subtitles"))
        return job

    # --- jobs ----------------------------------------------------------------------------
    def create_job(
        self,
        *,
        job_id: str,
        filename: str,
        input_name: str,
        target_language: str,
        subtitles: bool = True,
        burn_subtitles: bool = False,
        duration_sec: float | None = None,
        width: int | None = None,
        height: int | None = None,
        fps: float | None = None,
        fps_str: str | None = None,
        video_codec: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._tx() as conn:
            conn.execute(
                """INSERT INTO jobs (id, status, stage, progress, stage_progress, message, filename,
                       input_name, target_language, subtitles, burn_subtitles, duration_sec, width,
                       height, fps, fps_str, video_codec, created_at, updated_at)
                   VALUES (?, 'queued', 'queued', 0, 0, 'Waiting in the queue', ?, ?, ?, ?, ?, ?, ?,
                           ?, ?, ?, ?, ?, ?)""",
                (job_id, filename, input_name, target_language, int(subtitles), int(burn_subtitles),
                 duration_sec, width, height, fps, fps_str, video_codec, now, now),
            )
            # Read back inside the transaction: a worker may claim the job right after commit,
            # and the upload response must show the job as it was created (queued).
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        job = self._row_to_dict(row)
        assert job is not None
        return job

    def get(self, job_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        finally:
            conn.close()
        return self._row_to_dict(row)

    def count(self, status: str | None = None) -> int:
        conn = self._connect()
        try:
            if status:
                return conn.execute("SELECT COUNT(*) FROM jobs WHERE status = ?", (status,)).fetchone()[0]
            return conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        finally:
            conn.close()

    def claim(self, worker_id: str) -> dict[str, Any] | None:
        """Atomically move the oldest queued job to ``processing`` and return it (or None)."""
        now_iso = utc_now_iso()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT id FROM jobs WHERE status = 'queued' ORDER BY seq LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            cur = conn.execute(
                """UPDATE jobs SET status = 'processing', worker_id = ?, heartbeat_at = ?,
                       started_at = ?, updated_at = ?, message = 'Starting'
                   WHERE id = ? AND status = 'queued'""",
                (worker_id, time.time(), now_iso, now_iso, row["id"]),
            )
            if cur.rowcount != 1:  # cannot happen under BEGIN IMMEDIATE, but be explicit
                return None
            job_id = row["id"]
        return self.get(job_id)

    def heartbeat(self, job_id: str) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE jobs SET heartbeat_at = ? WHERE id = ? AND status = 'processing'",
                (time.time(), job_id),
            )

    def update_progress(
        self, job_id: str, stage: str, stage_progress: float, message: str | None = None
    ) -> None:
        overall = overall_progress(stage, stage_progress)
        with self._tx() as conn:
            conn.execute(
                """UPDATE jobs SET stage = ?, stage_progress = ?, progress = MAX(progress, ?),
                       message = COALESCE(?, message), heartbeat_at = ?, updated_at = ?
                   WHERE id = ? AND status = 'processing'""",
                (stage, round(max(0.0, min(1.0, stage_progress)), 4), overall, message,
                 time.time(), utc_now_iso(), job_id),
            )

    def update_fields(self, job_id: str, **fields: Any) -> None:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"cannot update columns: {sorted(unknown)}")
        if not fields:
            return
        values = []
        for key, value in fields.items():
            values.append(json.dumps(value, ensure_ascii=False) if key in _JSON_COLUMNS else value)
        assignments = ", ".join(f"{key} = ?" for key in fields)
        with self._tx() as conn:
            conn.execute(
                f"UPDATE jobs SET {assignments}, updated_at = ? WHERE id = ?",
                (*values, utc_now_iso(), job_id),
            )

    def add_warning(self, job_id: str, text: str) -> None:
        with self._tx() as conn:
            row = conn.execute("SELECT warnings FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return
            warnings = json.loads(row["warnings"] or "[]")
            if text not in warnings:
                warnings.append(text)
            conn.execute(
                "UPDATE jobs SET warnings = ?, updated_at = ? WHERE id = ?",
                (json.dumps(warnings, ensure_ascii=False), utc_now_iso(), job_id),
            )

    def complete(self, job_id: str, metrics: dict[str, Any] | None = None) -> None:
        now = utc_now_iso()
        with self._tx() as conn:
            conn.execute(
                """UPDATE jobs SET status = 'completed', stage = 'completed', progress = 1.0,
                       stage_progress = 1.0, message = 'Done', metrics = ?, error_code = NULL,
                       error_message = NULL, finished_at = ?, updated_at = ?
                   WHERE id = ?""",
                (json.dumps(metrics, ensure_ascii=False) if metrics is not None else None,
                 now, now, job_id),
            )

    def fail(self, job_id: str, code: str, message: str) -> None:
        """Mark the job failed. ``stage`` stays at the stage that was running (contract)."""
        now = utc_now_iso()
        with self._tx() as conn:
            conn.execute(
                """UPDATE jobs SET status = 'failed', error_code = ?,
                       error_message = ?, message = ?, finished_at = ?, updated_at = ?
                   WHERE id = ? AND status != 'completed'""",
                (code, message, message, now, now, job_id),
            )

    def recover_stale(self, stale_after_sec: float) -> list[str]:
        """Fail jobs stuck in ``processing`` whose worker stopped sending heartbeats."""
        cutoff = time.time() - stale_after_sec
        now = utc_now_iso()
        with self._tx() as conn:
            rows = conn.execute(
                """SELECT id FROM jobs WHERE status = 'processing'
                   AND (heartbeat_at IS NULL OR heartbeat_at < ?)""",
                (cutoff,),
            ).fetchall()
            ids = [r["id"] for r in rows]
            for job_id in ids:
                conn.execute(
                    """UPDATE jobs SET status = 'failed',
                           error_code = 'INTERNAL_ERROR', error_message = ?, message = ?,
                           finished_at = ?, updated_at = ?
                       WHERE id = ? AND status = 'processing'""",
                    (INTERRUPTED_MESSAGE, INTERRUPTED_MESSAGE, now, now, job_id),
                )
        return ids


_stores: dict[Path, JobStore] = {}
_stores_lock = threading.Lock()


def get_store(settings=None) -> JobStore:
    """The process-wide store for the configured DATA_DIR."""
    if settings is None:
        from .config import get_settings

        settings = get_settings()
    path = settings.db_path
    with _stores_lock:
        store = _stores.get(path)
        if store is None:
            settings.jobs_dir.mkdir(parents=True, exist_ok=True)
            store = JobStore(path)
            _stores[path] = store
        return store
