"""Persistent mutation outcome cache keyed by repo content and mutant diff."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .config import env_bool, env_int, env_str

_CACHEABLE = {"killed", "survived"}


def repo_fingerprint(repo: Path) -> str:
    digest = hashlib.sha256()
    extensions = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"}
    try:
        files = sorted(
            path
            for path in repo.rglob("*")
            if path.is_file()
            and path.suffix in extensions
            and ".git" not in path.parts
            and "node_modules" not in path.parts
        )
    except OSError:
        return ""
    for path in files:
        try:
            content = path.read_bytes()
        except OSError:
            continue
        digest.update(path.relative_to(repo).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(content)
        digest.update(b"\0")
    return digest.hexdigest()


def mutant_key(
    fingerprint: str,
    adapter: str,
    timeout: int,
    mutant: dict[str, Any],
) -> str:
    payload = json.dumps(
        {
            "repo": fingerprint,
            "adapter": adapter,
            "timeout": timeout,
            "file": mutant.get("file"),
            "line": mutant.get("line"),
            "col": mutant.get("col"),
            "before": mutant.get("before"),
            "after": mutant.get("after"),
            "operator": mutant.get("operator"),
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class MutationCache:
    """SQLite cache storing killed/survived outcomes for reused mutants."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = str(db_path or env_str("MUTANTE_CACHE_PATH", "data/mutation-cache.db"))
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS mutation_cache (
                    key TEXT PRIMARY KEY,
                    outcome_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def get(self, key: str) -> dict[str, Any] | None:
        ttl_hours = env_int("MUTANTE_CACHE_TTL_HOURS", 168, 1, 8760)
        cutoff = time.time() - ttl_hours * 3600
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT outcome_json, created_at FROM mutation_cache WHERE key = ?",
                (key,),
            ).fetchone()
            if row is None:
                return None
            if row["created_at"] < cutoff:
                conn.execute("DELETE FROM mutation_cache WHERE key = ?", (key,))
                return None
            try:
                return json.loads(row["outcome_json"])
            except json.JSONDecodeError:
                return None

    def put(self, key: str, outcome: dict[str, Any]) -> None:
        if outcome.get("status") not in _CACHEABLE:
            return
        stored = {
            "status": outcome.get("status"),
            "reason": outcome.get("reason", ""),
            "output_tail": outcome.get("output_tail", ""),
            "cached": True,
        }
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO mutation_cache (key, outcome_json, created_at) "
                "VALUES (?, ?, ?)",
                (key, json.dumps(stored), time.time()),
            )

    def clear(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM mutation_cache")


def cache_enabled() -> bool:
    return env_bool("MUTANTE_CACHE", False)


def clear_cache() -> None:
    MutationCache().clear()
