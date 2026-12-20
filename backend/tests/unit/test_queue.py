"""SQLite job queue (app/queue.py) on a temporary database."""
import threading
import time
import uuid

import pytest

from app.queue import INTERRUPTED_MESSAGE, JobStore


@pytest.fixture
def store(tmp_path):
    return JobStore(tmp_path / "jobs.db")


def add(store, n=1):
    ids = []
    for _ in range(n):
        job_id = uuid.uuid4().hex
        store.create_job(job_id=job_id, filename="a.mp4", input_name="input.mp4", target_language="fr")
        ids.append(job_id)
    return ids


def test_create_and_claim_in_order(store):
    first, second = add(store, 2)
    job = store.get(first)
    assert job["status"] == "queued" and job["stage"] == "queued" and job["warnings"] == []
    assert store.claim("w1")["id"] == first
    assert store.claim("w1")["id"] == second
    assert store.claim("w1") is None


def test_two_claimers_never_get_the_same_job(store):
    ids = add(store, 40)
    claimed: list[str] = []
    lock = threading.Lock()

    def worker(name):
        other = JobStore(store.db_path)  # separate connections, like separate processes
        while True:
            job = other.claim(name)
            if job is None:
                return
            with lock:
                claimed.append(job["id"])

    threads = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(claimed) == sorted(ids)
    assert len(set(claimed)) == len(claimed)


def test_progress_is_monotonic_and_failure_keeps_the_stage(store):
    (job_id,) = add(store)
    store.claim("w")
    store.update_progress(job_id, "transcribing", 0.5, "Transcribing")
    high = store.get(job_id)["progress"]
    store.update_progress(job_id, "transcribing", 0.1)
    assert store.get(job_id)["progress"] == high
    store.add_warning(job_id, "careful")
    store.add_warning(job_id, "careful")
    store.fail(job_id, "NO_SPEECH", "No speech.")
    job = store.get(job_id)
    assert (job["status"], job["stage"], job["error_code"]) == ("failed", "transcribing", "NO_SPEECH")
    assert job["warnings"] == ["careful"]


def test_complete(store):
    (job_id,) = add(store)
    store.claim("w")
    store.complete(job_id, {"lines": 3})
    job = store.get(job_id)
    assert (job["status"], job["stage"], job["progress"], job["metrics"]) == \
        ("completed", "completed", 1.0, {"lines": 3})


def test_recover_stale_fails_interrupted_jobs(store):
    stale, fresh = add(store, 2)
    store.claim("w")
    store.claim("w")
    store.update_progress(stale, "syncing_lips", 0.2)
    with store._tx() as conn:
        conn.execute("UPDATE jobs SET heartbeat_at = ? WHERE id = ?", (time.time() - 1000, stale))
    assert store.recover_stale(90) == [stale]
    job = store.get(stale)
    assert (job["status"], job["stage"], job["error_code"]) == ("failed", "syncing_lips", "INTERNAL_ERROR")
    assert job["error_message"] == INTERRUPTED_MESSAGE
    assert store.get(fresh)["status"] == "processing"
