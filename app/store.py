"""SQLite-backed job persistence with event log for SSE."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .config import env_int, env_str


class JobStore:
    """Thread-safe SQLite job store using short-lived connections."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = str(db_path or env_str("MUTANTE_DB_PATH", "data/mutante.db"))
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL DEFAULT '',
                    message TEXT NOT NULL DEFAULT '',
                    progress_done INTEGER NOT NULL DEFAULT 0,
                    progress_total INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    result_json TEXT,
                    error TEXT,
                    error_output TEXT NOT NULL DEFAULT '',
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    payload_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS job_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    FOREIGN KEY(job_id) REFERENCES jobs(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_events_job ON job_events(job_id, id);
                CREATE TABLE IF NOT EXISTS api_usage (
                    api_key TEXT NOT NULL,
                    day TEXT NOT NULL,
                    count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(api_key, day)
                );
                CREATE TABLE IF NOT EXISTS webhook_deliveries (
                    delivery_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )

    @staticmethod
    def _row_to_job(row: sqlite3.Row, include_result: bool = True) -> dict[str, Any]:
        job: dict[str, Any] = {
            "id": row["id"],
            "status": row["status"],
            "stage": row["stage"],
            "message": row["message"],
            "progress": {
                "done": row["progress_done"],
                "total": row["progress_total"],
            },
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "error": row["error"],
            "error_output": row["error_output"],
            "cancel_requested": bool(row["cancel_requested"]),
        }
        if include_result:
            raw = row["result_json"]
            job["result"] = json.loads(raw) if raw else None
        return job

    def create_job(
        self,
        job_id: str,
        payload: dict[str, Any] | None = None,
        status: str = "queued",
        message: str = "Queued…",
    ) -> dict[str, Any]:
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    id, status, stage, message, created_at, updated_at,
                    payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    status,
                    status,
                    message,
                    now,
                    now,
                    json.dumps(payload or {}),
                ),
            )
            conn.execute(
                "INSERT INTO job_events (job_id, event_type, data_json, created_at) "
                "VALUES (?, ?, ?, ?)",
                (
                    job_id,
                    "progress",
                    json.dumps(
                        {
                            "id": job_id,
                            "status": status,
                            "stage": status,
                            "message": message,
                            "progress": {"done": 0, "total": 0},
                        }
                    ),
                    now,
                ),
            )
        return self.get_job(job_id)  # type: ignore[return-value]

    def update_job(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "status",
            "stage",
            "message",
            "result",
            "error",
            "error_output",
            "cancel_requested",
        }
        updates: list[str] = []
        values: list[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key == "result":
                updates.append("result_json = ?")
                values.append(json.dumps(value) if value is not None else None)
            elif key == "cancel_requested":
                updates.append("cancel_requested = ?")
                values.append(1 if value else 0)
            else:
                updates.append(f"{key} = ?")
                values.append(value)
        if not updates:
            return self.get_job(job_id)
        progress = fields.get("progress")
        if isinstance(progress, dict):
            updates.append("progress_done = ?")
            values.append(int(progress.get("done", 0)))
            updates.append("progress_total = ?")
            values.append(int(progress.get("total", 0)))
        now = time.time()
        updates.append("updated_at = ?")
        values.append(now)
        values.append(job_id)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE jobs SET {', '.join(updates)} WHERE id = ?",  # noqa: S608
                values,
            )
        job = self.get_job(job_id, include_result=False)
        if job is not None:
            self.add_event(job_id, "progress", job)
        return self.get_job(job_id)

    def add_event(self, job_id: str, event_type: str, data: dict[str, Any]) -> int:
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO job_events (job_id, event_type, data_json, created_at) "
                "VALUES (?, ?, ?, ?)",
                (job_id, event_type, json.dumps(data), time.time()),
            )
            return int(cursor.lastrowid or 0)

    def get_events(self, job_id: str, after_id: int = 0) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, event_type, data_json, created_at FROM job_events "
                "WHERE job_id = ? AND id > ? ORDER BY id ASC",
                (job_id, after_id),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "type": row["event_type"],
                "data": json.loads(row["data_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def get_job(self, job_id: str, include_result: bool = True) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        return self._row_to_job(row, include_result=include_result)

    def list_jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        jobs: list[dict[str, Any]] = []
        for row in rows:
            job = self._row_to_job(row, include_result=False)
            raw = row["result_json"]
            if raw:
                try:
                    result = json.loads(raw)
                except json.JSONDecodeError:
                    result = {}
                job["repo_url"] = result.get("repo_url")
                job["summary"] = result.get("summary")
            jobs.append(job)
        return jobs

    def list_completed_results(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, created_at, result_json FROM jobs "
                "WHERE status = 'done' AND result_json IS NOT NULL "
                "ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        entries: list[dict[str, Any]] = []
        for row in rows:
            try:
                result = json.loads(row["result_json"])
            except json.JSONDecodeError:
                continue
            entries.append(
                {
                    "id": row["id"],
                    "created_at": row["created_at"],
                    "result": result,
                }
            )
        return entries

    def previous_completed_result(
        self, repo_url: str | None, exclude_job_id: str | None = None
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        if not repo_url:
            return None
        for entry in self.list_completed_results(limit=200):
            if entry["id"] == exclude_job_id:
                continue
            result = entry.get("result") or {}
            if result.get("repo_url") == repo_url:
                return entry, result
        return None

    def request_cancel(self, job_id: str) -> dict[str, Any] | None:
        return self.update_job(job_id, cancel_requested=True)

    def is_cancel_requested(self, job_id: str) -> bool:
        job = self.get_job(job_id, include_result=False)
        return bool(job and job.get("cancel_requested"))

    def mark_interrupted(self) -> int:
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "UPDATE jobs SET status='error', stage='error', "
                "message='Interrupted by server restart', "
                "error='Interrupted by server restart', updated_at=? "
                "WHERE status IN ('queued', 'running')",
                (time.time(),),
            )
            return int(cursor.rowcount or 0)

    def cleanup_expired(self, ttl_hours: float | None = None) -> int:
        ttl = ttl_hours if ttl_hours is not None else env_int("MUTANTE_JOB_TTL_HOURS", 72, 1, 8760)
        cutoff = time.time() - ttl * 3600
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM jobs WHERE updated_at < ? "
                "AND status IN ('done', 'error', 'cancelled')",
                (cutoff,),
            )
            conn.execute(
                "DELETE FROM webhook_deliveries WHERE created_at < ?",
                (cutoff,),
            )
            return int(cursor.rowcount or 0)

    def claim_webhook_delivery(self, delivery_id: str, job_id: str) -> bool:
        """Record a delivery id; return False when it was already claimed."""
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO webhook_deliveries "
                "(delivery_id, job_id, created_at) VALUES (?, ?, ?)",
                (delivery_id, job_id, time.time()),
            )
            return cursor.rowcount > 0

    def release_webhook_delivery(self, delivery_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "DELETE FROM webhook_deliveries WHERE delivery_id = ?",
                (delivery_id,),
            )

    def consume_quota(self, api_key: str, limit: int, day: str | None = None) -> tuple[bool, int]:
        day = day or time.strftime("%Y-%m-%d", time.gmtime())
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT count FROM api_usage WHERE api_key = ? AND day = ?",
                (api_key, day),
            ).fetchone()
            used = int(row["count"]) if row else 0
            if used >= limit:
                return False, used
            conn.execute(
                "INSERT INTO api_usage (api_key, day, count) VALUES (?, ?, 1) "
                "ON CONFLICT(api_key, day) DO UPDATE SET count = count + 1",
                (api_key, day),
            )
            return True, used + 1

    def quota_used(self, api_key: str, day: str | None = None) -> int:
        day = day or time.strftime("%Y-%m-%d", time.gmtime())
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT count FROM api_usage WHERE api_key = ? AND day = ?",
                (api_key, day),
            ).fetchone()
        return int(row["count"]) if row else 0

    def close(self) -> None:
        """No persistent connection to close; kept for API symmetry."""


_stores: dict[str, JobStore] = {}
_stores_lock = threading.Lock()


def get_store(db_path: str | None = None) -> JobStore:
    path = str(db_path or env_str("MUTANTE_DB_PATH", "data/mutante.db"))
    with _stores_lock:
        store = _stores.get(path)
        if store is None:
            store = JobStore(path)
            _stores[path] = store
        return store


def reset_stores() -> None:
    with _stores_lock:
        _stores.clear()
