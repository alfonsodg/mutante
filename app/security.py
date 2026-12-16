"""Security helpers: URL validation, secret redaction, rate limiting, paths."""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

from .config import env_bool, env_str
from .errors import AnalysisError

GITHUB_RE = re.compile(
    r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$"
)
SECRET_KEY_RE = re.compile(
    r"(TOKEN|KEY|SECRET|PASSWORD|PASSWD|CREDENTIAL)", re.IGNORECASE
)
TOKEN_PATTERNS = [
    re.compile(r"github_pat_[A-Za-z0-9_]+"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._-]{12,}"),
]
REDACTED = "[REDACTED]"


def validate_github_url(url: str) -> str:
    url = (url or "").strip()
    if any(ch in url for ch in ("?", "#", "@", " ", "\n", "\t")):
        raise AnalysisError(
            "Only public GitHub repository URLs are supported, for example "
            "https://github.com/owner/repo"
        )
    match = GITHUB_RE.match(url)
    if not match:
        raise AnalysisError(
            "Only public GitHub repository URLs are supported, for example "
            "https://github.com/owner/repo"
        )
    owner, repo = match.group(1), match.group(2)
    if owner in {".", ".."} or repo in {".", ".."}:
        raise AnalysisError("Invalid GitHub repository URL.")
    return f"https://github.com/{owner}/{repo}.git"


def private_repo_allowed(url: str) -> bool:
    """Return True when a repo slug is allowlisted for private cloning."""
    if not env_bool("MUTANTE_ALLOW_PRIVATE", False):
        return False
    match = GITHUB_RE.match((url or "").strip())
    if not match:
        return False
    slug = f"{match.group(1)}/{match.group(2)}".lower()
    allowed = {
        item.strip().lower()
        for item in env_str("MUTANTE_PRIVATE_REPOS", "").split(",")
        if item.strip()
    }
    return slug in allowed


def private_clone_token(url: str) -> str | None:
    if not private_repo_allowed(url):
        return None
    token = env_str("GITHUB_TOKEN", "").strip()
    return token or None


def secret_values(env: dict[str, str] | None = None) -> list[str]:
    source = env if env is not None else os.environ
    values: list[str] = []
    for key, value in source.items():
        if not value or len(value) < 8:
            continue
        if SECRET_KEY_RE.search(key):
            values.append(value)
    values.sort(key=len, reverse=True)
    return values


def redact_secrets(text: str, extra_values: list[str] | None = None) -> str:
    if not text:
        return text
    result = text
    for value in secret_values() + (extra_values or []):
        if value and len(value) >= 8:
            result = result.replace(value, REDACTED)
    for pattern in TOKEN_PATTERNS:
        result = pattern.sub(REDACTED, result)
    return result


def resolve_inside(root: Path, relative: str) -> Path:
    root_resolved = root.resolve()
    candidate = (root_resolved / relative).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError as exc:
        raise AnalysisError("Mutant path escapes the repository copy.") from exc
    return candidate


def repo_stats(root: Path) -> tuple[int, int]:
    """Return (total_bytes, file_count) excluding .git."""
    total = 0
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for name in filenames:
            path = Path(dirpath) / name
            try:
                if path.is_symlink():
                    continue
                total += path.stat().st_size
                count += 1
            except OSError:
                continue
    return total, count


def enforce_repo_limits(root: Path, max_bytes: int, max_files: int) -> None:
    total, count = repo_stats(root)
    if total > max_bytes:
        raise AnalysisError(
            f"Repository is too large ({total // 1024} KB > {max_bytes // 1024} KB limit)."
        )
    if count > max_files:
        raise AnalysisError(
            f"Repository has too many files ({count} > {max_files} limit)."
        )


class RateLimiter:
    """In-memory token bucket keyed by client identifier."""

    def __init__(
        self, capacity: int = 20, refill_per_second: float = 20 / 60.0
    ) -> None:
        self.capacity = max(1, capacity)
        self.refill_per_second = max(0.001, refill_per_second)
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> tuple[bool, float]:
        now = time.monotonic() if now is None else now
        with self._lock:
            tokens, last = self._buckets.get(key, (float(self.capacity), now))
            tokens = min(
                float(self.capacity), tokens + (now - last) * self.refill_per_second
            )
            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, now)
                return True, 0.0
            retry_after = (1.0 - tokens) / self.refill_per_second
            self._buckets[key] = (tokens, now)
            return False, retry_after


_rate_limiter: RateLimiter | None = None
_rate_limiter_lock = threading.Lock()


def get_rate_limiter() -> RateLimiter:
    global _rate_limiter
    with _rate_limiter_lock:
        if _rate_limiter is None:
            capacity = int(os.environ.get("MUTANTE_RATE_LIMIT", "20"))
            per_minute = float(
                os.environ.get("MUTANTE_RATE_LIMIT_PER_MINUTE", str(max(1, capacity)))
            )
            _rate_limiter = RateLimiter(capacity, per_minute / 60.0)
        return _rate_limiter


def reset_rate_limiter() -> None:
    global _rate_limiter
    with _rate_limiter_lock:
        _rate_limiter = None

class ConcurrencyLimiter:
    """In-memory per-client limit on simultaneously active analyses."""

    def __init__(self, limit: int = 2) -> None:
        self.limit = max(0, limit)
        self._active: dict[str, int] = {}
        self._lock = threading.Lock()

    def acquire(self, key: str) -> bool:
        if self.limit == 0:
            return True
        with self._lock:
            current = self._active.get(key, 0)
            if current >= self.limit:
                return False
            self._active[key] = current + 1
            return True

    def release(self, key: str) -> None:
        with self._lock:
            current = self._active.get(key, 0)
            if current <= 1:
                self._active.pop(key, None)
            else:
                self._active[key] = current - 1

    def active(self, key: str) -> int:
        with self._lock:
            return self._active.get(key, 0)


_concurrency_limiter: ConcurrencyLimiter | None = None
_concurrency_lock = threading.Lock()


def get_concurrency_limiter() -> ConcurrencyLimiter:
    global _concurrency_limiter
    with _concurrency_lock:
        if _concurrency_limiter is None:
            limit = int(os.environ.get("MUTANTE_MAX_ACTIVE_PER_CLIENT", "2"))
            _concurrency_limiter = ConcurrencyLimiter(limit)
        return _concurrency_limiter


def reset_concurrency_limiter() -> None:
    global _concurrency_limiter
    with _concurrency_lock:
        _concurrency_limiter = None

