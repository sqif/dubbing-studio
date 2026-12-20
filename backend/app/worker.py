"""Queue worker: ``python -m app.worker`` (standalone) or a thread inside the API process.

Each worker claims the oldest queued job, runs the pipeline, and sends a heartbeat every few
seconds while it works. On start (and every 30 s) jobs left in ``processing`` whose heartbeat
is older than STALE_JOB_SEC are marked failed ("interrupted").
"""
from __future__ import annotations

import logging
import os
import socket
import sqlite3
import threading
import time
import uuid

from .config import Settings, get_settings
from .pipeline import run_job
from .queue import JobStore, get_store

log = logging.getLogger(__name__)

HEARTBEAT_SEC = 10.0
RECOVER_EVERY_SEC = 30.0


class Worker:
    def __init__(self, settings: Settings | None = None, store: JobStore | None = None,
                 worker_id: str | None = None) -> None:
        self.settings = settings or get_settings()
        self.store = store or get_store(self.settings)
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.stop_event = threading.Event()

    def recover(self) -> None:
        try:
            ids = self.store.recover_stale(self.settings.stale_job_sec)
        except sqlite3.Error:
            log.exception("recovering stale jobs failed")
            return
        for job_id in ids:
            log.warning("job %s was interrupted (no heartbeat); marked failed", job_id)

    def _heartbeat(self, job_id: str, done: threading.Event) -> None:
        while not done.wait(HEARTBEAT_SEC):
            try:
                self.store.heartbeat(job_id)
            except sqlite3.Error:
                log.exception("heartbeat failed for %s", job_id)

    def process(self, job_id: str) -> None:
        done = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(job_id, done), daemon=True,
                                name=f"heartbeat-{job_id[:8]}")
        beat.start()
        try:
            run_job(job_id, self.store, self.settings)
        except Exception:  # noqa: BLE001 - run_job records its own errors; this is a last guard
            log.exception("job %s crashed outside the pipeline", job_id)
            try:
                self.store.fail(job_id, "INTERNAL_ERROR", "Processing failed unexpectedly.")
            except sqlite3.Error:
                pass
        finally:
            done.set()
            beat.join(timeout=2)

    def run_once(self) -> bool:
        """Claim and process one job. Returns False when the queue was empty."""
        job = self.store.claim(self.worker_id)
        if job is None:
            return False
        log.info("worker %s claimed job %s", self.worker_id, job["id"])
        self.process(job["id"])
        return True

    def run(self) -> None:
        log.info("worker %s started (data: %s, providers: %s)", self.worker_id,
                 self.settings.data_path, self.settings.providers())
        self.recover()
        last_recover = time.monotonic()
        while not self.stop_event.is_set():
            if time.monotonic() - last_recover > RECOVER_EVERY_SEC:
                self.recover()
                last_recover = time.monotonic()
            try:
                worked = self.run_once()
            except sqlite3.Error:
                log.exception("queue error")
                worked = False
            if not worked:
                self.stop_event.wait(self.settings.worker_poll_sec)
        log.info("worker %s stopped", self.worker_id)

    def stop(self) -> None:
        self.stop_event.set()


class EmbeddedWorker:
    def __init__(self, worker: Worker, thread: threading.Thread) -> None:
        self.worker = worker
        self.thread = thread

    def stop(self, timeout: float = 5.0) -> None:
        self.worker.stop()
        self.thread.join(timeout=timeout)


def start_embedded_worker(settings: Settings | None = None, store: JobStore | None = None) -> EmbeddedWorker:
    worker = Worker(settings, store)
    thread = threading.Thread(target=worker.run, name="dubbing-worker", daemon=True)
    thread.start()
    return EmbeddedWorker(worker, thread)


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, str(level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("app").setLevel(getattr(logging, str(level).upper(), logging.INFO))


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    worker = Worker(settings)
    try:
        worker.run()
    except KeyboardInterrupt:
        log.info("stopping")
        worker.stop()


if __name__ == "__main__":
    main()
