"""Repository cloning, stale temp cleanup and baseline execution."""

from __future__ import annotations

import base64
import os
import re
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

GIT_REF_RE = re.compile(r"^[A-Za-z0-9_./-]+$")


def validate_git_ref(ref: str) -> str:
    value = (ref or "").strip()
    if not value or not GIT_REF_RE.match(value) or ".." in value or value.startswith(("-", "/")):
        raise AnalysisError("Invalid git ref.")
    return value


def _git_env() -> dict[str, str]:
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
    return env


def _git_base(token: str | None) -> list[str]:
    cmd = ["git"]
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        cmd.extend(["-c", f"http.extraHeader=AUTHORIZATION: basic {basic}"])
    return cmd


def _run_git(
    cmd: list[str],
    cwd: Path,
    timeout: int,
    cancel_event: threading.Event | None,
    token: str | None,
    action: str,
) -> None:
    result = LocalSandbox().run(cmd, cwd, timeout, _git_env(), cancel_event)
    if result.cancelled:
        raise CancelledError()
    detail = _tail(result.output.replace(token, "[REDACTED]") if token else result.output)
    if result.timed_out:
        raise AnalysisError(f"{action} timed out after {timeout}s.", detail)
    if result.code != 0:
        hint = (
            "Could not clone the repository. Check the allowlist and GITHUB_TOKEN."
            if token
            else "Could not clone the repository. Is it public?"
        )
        if action != "Cloning the repository":
            hint = f"{action} failed. Check that the ref exists and the token can read it."
        raise AnalysisError(hint, detail)


def clone_repo(
    url: str,
    workdir: Path,
    timeout: int = 60,
    cancel_event: threading.Event | None = None,
    token: str | None = None,
    ref: str | None = None,
) -> Path:
    dest = workdir / "repo"
    base = _git_base(token)
    clone_cmd = base + [
        "clone",
        "--depth",
        "1",
        "--single-branch",
        "--no-recurse-submodules",
        url,
        str(dest),
    ]
    _run_git(clone_cmd, workdir, timeout, cancel_event, token, "Cloning the repository")
    if not dest.is_dir():
        raise AnalysisError("Could not clone the repository. Is it public?")
    if ref:
        validated = validate_git_ref(ref)
        fetch_cmd = base + [
            "-C",
            str(dest),
            "fetch",
            "--depth",
            "1",
            "origin",
            validated,
        ]
        _run_git(fetch_cmd, workdir, timeout, cancel_event, token, "Fetching the pull request ref")
        checkout_cmd = ["git", "-C", str(dest), "checkout", "--detach", "FETCH_HEAD"]
        _run_git(
            checkout_cmd, workdir, timeout, cancel_event, token, "Checking out the pull request ref"
        )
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
