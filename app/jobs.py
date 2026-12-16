"""Bounded worker queue for analysis jobs with cancellation support."""

from __future__ import annotations

import queue
import threading
import time
from typing import Any, Callable

from .config import env_int
from .errors import AnalysisError, CancelledError
from .store import JobStore

JobFn = Callable[[str, dict[str, Any], threading.Event], dict[str, Any]]


class JobManager:
    def __init__(
        self, store: JobStore, job_fn: JobFn, workers: int | None = None
    ) -> None:
        self.store = store
        self.job_fn = job_fn
        self.workers = workers or env_int("MUTANTE_MAX_CONCURRENT_JOBS", 2, 1, 8)
        self._queue: queue.Queue[str] = queue.Queue()
        self._pending: list[str] = []
        self._active: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._stopped = False
        self._last_cleanup = 0.0

    def start(self) -> None:
        if self._threads:
            return
        self.store.mark_interrupted()
        for index in range(self.workers):
            thread = threading.Thread(
                target=self._worker,
                name=f"mutante-worker-{index}",
                daemon=True,
            )
            thread.start()
            self._threads.append(thread)

    def submit(self, job_id: str, payload: dict[str, Any]) -> int:
        with self._lock:
            self._pending.append(job_id)
            position = len(self._pending)
        self._queue.put(job_id)
        return position

    def cancel(self, job_id: str) -> bool:
        job = self.store.get_job(job_id, include_result=False)
        if job is None:
            return False
        self.store.request_cancel(job_id)
        with self._lock:
            if job_id in self._pending:
                self._pending.remove(job_id)
                self.store.update_job(
                    job_id,
                    status="cancelled",
                    stage="cancelled",
                    message="Cancelled before start.",
                )
                return True
            event = self._active.get(job_id)
        if event is not None:
            event.set()
        elif job["status"] in {"done", "error", "cancelled"}:
            return False
        else:
            self.store.update_job(
                job_id,
                status="cancelled",
                stage="cancelled",
                message="Cancelled.",
            )
        return True

    def _worker(self) -> None:
        while not self._stopped:
            try:
                job_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                self._maybe_cleanup()
                continue
            try:
                with self._lock:
                    if job_id in self._pending:
                        self._pending.remove(job_id)
                    event = threading.Event()
                    self._active[job_id] = event
                job = self.store.get_job(job_id, include_result=False)
                if job is None or job["status"] == "cancelled":
                    continue
                payload = self._payload(job_id)
                self.store.update_job(
                    job_id,
                    status="running",
                    stage="starting",
                    message="Starting analysis…",
                )
                try:
                    result = self.job_fn(job_id, payload, event)
                    if event.is_set():
                        raise CancelledError()
                    self.store.update_job(
                        job_id,
                        status="done",
                        stage="done",
                        result=result,
                        message="Analysis complete.",
                    )
                except CancelledError:
                    self.store.update_job(
                        job_id,
                        status="cancelled",
                        stage="cancelled",
                        message="Job cancelled.",
                    )
                except AnalysisError as exc:
                    self.store.update_job(
                        job_id,
                        status="error",
                        stage="error",
                        message=exc.message,
                        error=exc.message,
                        error_output=exc.output,
                    )
                except Exception as exc:  # noqa: BLE001
                    self.store.update_job(
                        job_id,
                        status="error",
                        stage="error",
                        message="Unexpected error while analyzing the repository.",
                        error=f"{type(exc).__name__}: {exc}",
                    )
            finally:
                with self._lock:
                    self._active.pop(job_id, None)
                self._queue.task_done()

    def _maybe_cleanup(self) -> None:
        now = time.monotonic()
        with self._lock:
            if now - self._last_cleanup < 60.0:
                return
            self._last_cleanup = now
        try:
            self.store.cleanup_expired()
        except Exception:  # noqa: BLE001
            return

    def _payload(self, job_id: str) -> dict[str, Any]:
        import json  # noqa: PLC0415

        job = self.store.get_job(job_id, include_result=False)
        if job is None:
            return {}
        # payload is stored separately in DB; retrieve directly
        with self.store._lock, self.store._connect() as conn:  # noqa: SLF001
            row = conn.execute(
                "SELECT payload_json FROM jobs WHERE id = ?", (job_id,)
            ).fetchone()
        if row is None:
            return {}
        try:
            return json.loads(row["payload_json"])
        except json.JSONDecodeError:
            return {}

    def queue_position(self, job_id: str) -> int | None:
        with self._lock:
            if job_id in self._pending:
                return self._pending.index(job_id) + 1
        return None

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "workers": self.workers,
                "active": len(self._active),
                "queued": len(self._pending),
            }

    def shutdown(self) -> None:
        self._stopped = True
