"""Repository cloning, stale temp cleanup and baseline execution."""

from __future__ import annotations

import base64
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from .adapters.base import LanguageAdapter
from .config import env_int
from .errors import AnalysisError, CancelledError
from .execution import tail as _tail
from .execution import test_env as _test_env
from .sandbox import BaseSandbox, LocalSandbox


def clone_repo(
    url: str,
    workdir: Path,
    timeout: int = 60,
    cancel_event: threading.Event | None = None,
    token: str | None = None,
) -> Path:
    dest = workdir / "repo"
    cmd = ["git"]
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        cmd.extend(["-c", f"http.extraHeader=AUTHORIZATION: basic {basic}"])
    cmd.extend([
        "clone",
        "--depth",
        "1",
        "--single-branch",
        "--no-recurse-submodules",
        url,
        str(dest),
    ])
    safe_keys = {
        "PATH",
        "HOME",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "XDG_CONFIG_HOME",
    }
    env = {k: v for k, v in os.environ.items() if k in safe_keys}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    result = LocalSandbox().run(cmd, workdir, timeout, env, cancel_event)
    if result.cancelled:
        raise CancelledError()
    if result.timed_out:
        raise AnalysisError(
            f"Cloning the repository timed out after {timeout}s.", _tail(result.output)
        )
    if result.code != 0 or not dest.is_dir():
        raise AnalysisError("Could not clone the repository. Is it public?", _tail(result.output))
    return dest


def run_baseline(
    repo: Path,
    adapter: LanguageAdapter,
    timeout: int,
    sandbox: BaseSandbox,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    cmd = adapter.test_command(repo)

    def attempt():
        return sandbox.run(cmd, repo, timeout, _test_env(repo), cancel_event)

    result = attempt()
    attempts = 1
    if result.cancelled:
        raise CancelledError()
    failed = result.timed_out or result.code != 0
    if failed:
        retry = attempt()
        attempts = 2
        if retry.cancelled:
            raise CancelledError()
        retry_passed = not retry.timed_out and retry.code == 0
        if retry_passed:
            raise AnalysisError(
                "Baseline tests are flaky: they failed once and passed on retry. "
                "Stabilize the suite before mutation testing.",
                _tail(result.output),
            )
        result = retry
    duration = round(time.monotonic() - started, 2)
    if result.timed_out:
        raise AnalysisError(
            f"Baseline tests timed out after {timeout}s. Mutante does not mutate a repo whose suite does not finish.",
            _tail(result.output),
        )
    if adapter.name == "python" and result.code == 5:
        raise AnalysisError("pytest collected no tests in this repository.", _tail(result.output))
    if result.code != 0:
        raise AnalysisError(
            "Baseline tests are failing. Mutante will not mutate a red suite — fix the tests first.",
            _tail(result.output),
        )
    return {
        "runner": adapter.display_name,
        "language": adapter.name,
        "passed": True,
        "attempts": attempts,
        "duration_s": duration,
        "output_tail": _tail(result.output),
    }


def cleanup_stale_temp() -> None:
    base = Path(tempfile.gettempdir())
    ttl_hours = env_int("MUTANTE_TEMP_TTL_HOURS", 24, 1, 720)
    cutoff = time.time() - ttl_hours * 3600
    try:
        candidates = list(base.glob("mutante-job-*"))
    except OSError:
        return
    for path in candidates:
        try:
            if path.is_dir() and path.stat().st_mtime < cutoff:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            continue
