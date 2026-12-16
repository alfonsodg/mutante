import threading
import time

import pytest

from app.errors import CancelledError
from app.jobs import JobManager
from app.store import JobStore


def test_store_persists_jobs_across_instances(tmp_path):
    db = tmp_path / "jobs.db"
    store = JobStore(db)
    store.create_job("job1", payload={"sample": True})
    store.update_job(
        "job1",
        status="done",
        stage="done",
        message="done",
        result={"summary": {"score": 50}},
        progress={"done": 2, "total": 2},
    )
    reopened = JobStore(db)
    job = reopened.get_job("job1")
    assert job is not None
    assert job["status"] == "done"
    assert job["result"]["summary"]["score"] == 50
    assert job["progress"] == {"done": 2, "total": 2}
    events = reopened.get_events("job1")
    assert len(events) >= 2


def test_store_list_and_cleanup_expired(tmp_path):
    db = tmp_path / "jobs.db"
    store = JobStore(db)
    store.create_job("old", payload={})
    store.update_job("old", status="done", stage="done", message="done")
    store.create_job("active", payload={})
    with store._lock, store._connect() as conn:  # noqa: SLF001
        conn.execute(
            "UPDATE jobs SET updated_at = ? WHERE id = ?",
            (time.time() - 10 * 3600, "old"),
        )
    removed = store.cleanup_expired(ttl_hours=1)
    assert removed == 1
    assert store.get_job("old") is None
    assert store.get_job("active") is not None
    jobs = store.list_jobs()
    assert [job["id"] for job in jobs] == ["active"]


def test_store_mark_interrupted(tmp_path):
    store = JobStore(tmp_path / "jobs.db")
    store.create_job("running", payload={})
    store.update_job("running", status="running", stage="running")
    assert store.mark_interrupted() == 1
    job = store.get_job("running")
    assert job["status"] == "error"
    assert "restart" in job["message"].lower()


def test_job_manager_queue_and_concurrency(tmp_path):
    store = JobStore(tmp_path / "jobs.db")
    active = 0
    max_active = 0
    order = []
    lock = threading.Lock()

    def job_fn(job_id, payload, cancel_event):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
            order.append(job_id)
        time.sleep(0.15)
        with lock:
            active -= 1
        return {"id": job_id}

    manager = JobManager(store, job_fn, workers=1)
    manager.start()
    for index in range(3):
        job_id = f"job{index}"
        store.create_job(job_id, payload={})
        manager.submit(job_id, {})
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        statuses = [store.get_job(f"job{i}")["status"] for i in range(3)]
        if all(status == "done" for status in statuses):
            break
        time.sleep(0.05)
    assert order == ["job0", "job1", "job2"]
    assert max_active == 1
    manager.shutdown()


def test_job_manager_cancel_running_and_pending(tmp_path):
    store = JobStore(tmp_path / "jobs.db")
    started = threading.Event()

    def job_fn(job_id, payload, cancel_event):
        started.set()
        while not cancel_event.is_set():
            time.sleep(0.02)
        raise CancelledError()

    manager = JobManager(store, job_fn, workers=1)
    manager.start()
    store.create_job("run", payload={})
    store.create_job("wait", payload={})
    manager.submit("run", {})
    manager.submit("wait", {})
    assert started.wait(2)
    assert manager.queue_position("wait") == 1
    assert manager.cancel("wait") is True
    assert store.get_job("wait")["status"] == "cancelled"
    assert manager.cancel("run") is True
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if store.get_job("run")["status"] == "cancelled":
            break
        time.sleep(0.05)
    assert store.get_job("run")["status"] == "cancelled"
    assert manager.cancel("missing") is False
    manager.shutdown()


def test_job_manager_error_paths(tmp_path):
    from app.errors import AnalysisError

    store = JobStore(tmp_path / "jobs.db")

    def job_fn(job_id, payload, cancel_event):
        if payload.get("kind") == "analysis":
            raise AnalysisError("baseline failed", "output")
        raise RuntimeError("boom")

    manager = JobManager(store, job_fn, workers=1)
    manager.start()
    store.create_job("a", payload={"kind": "analysis"})
    store.create_job("b", payload={"kind": "runtime"})
    manager.submit("a", {})
    manager.submit("b", {})
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if all(store.get_job(j)["status"] == "error" for j in ("a", "b")):
            break
        time.sleep(0.05)
    assert store.get_job("a")["error"] == "baseline failed"
    assert store.get_job("a")["error_output"] == "output"
    assert "RuntimeError" in store.get_job("b")["error"]
    manager.shutdown()


@pytest.mark.parametrize("job_id", ["missing"])
def test_store_missing_job(tmp_path, job_id):
    store = JobStore(tmp_path / "jobs.db")
    assert store.get_job(job_id) is None
    assert store.update_job(job_id, status="done") is None
