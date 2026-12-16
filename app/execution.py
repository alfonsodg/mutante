"""Shared helpers for executing commands and mutants in temporary copies."""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any

from .adapters.base import LanguageAdapter
from .errors import CancelledError
from .sandbox import BaseSandbox
from .security import redact_secrets, resolve_inside

COPY_IGNORE_NAMES = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "env",
    "node_modules",
    ".mutante-deps",
    ".tox",
}
DEPENDENCY_DIRS = (".mutante-deps", "node_modules")


def tail(text: str, limit: int = 1200) -> str:
    text = redact_secrets((text or "").strip())
    if len(text) <= limit:
        return text
    return "…" + text[-limit:]


def copy_ignore(directory: str, names: list[str]) -> set[str]:
    ignored = {name for name in names if name in COPY_IGNORE_NAMES}
    base = Path(directory)
    for name in names:
        if name in ignored:
            continue
        try:
            if (base / name).is_symlink():
                ignored.add(name)
        except OSError:
            continue
    return ignored


def python_path(repo: Path) -> str:
    deps = repo / ".mutante-deps"
    if deps.is_dir():
        return f"{repo}{os.pathsep}{deps}"
    return str(repo)


def test_env(repo: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("PYTEST_ADDOPTS", None)
    env["PYTHONPATH"] = python_path(repo)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def link_dependencies(source_repo: Path, copy: Path) -> None:
    """Expose installed dependency trees in a mutant copy without copying bytes."""
    for name in DEPENDENCY_DIRS:
        source = source_repo / name
        if not source.is_dir() or (copy / name).exists():
            continue
        dest = copy / name
        try:
            shutil.copytree(source, dest, symlinks=True, copy_function=os.link)
        except OSError:
            shutil.rmtree(dest, ignore_errors=True)
            try:
                shutil.copytree(source, dest, symlinks=True)
            except OSError:
                shutil.rmtree(dest, ignore_errors=True)


def mutant_command(adapter: LanguageAdapter, copy: Path) -> list[str]:
    cmd = adapter.test_command(copy)
    if adapter.name == "python":
        cmd = [*cmd, "--maxfail=1"]
    return cmd


def run_mutant(
    source_repo: Path,
    mutant: dict[str, Any],
    timeout: int,
    scratch_root: Path,
    sandbox: BaseSandbox,
    adapter: LanguageAdapter,
    cancel_event: threading.Event | None,
) -> dict[str, Any]:
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError()
    workdir = Path(tempfile.mkdtemp(prefix=f"{mutant['id']}-", dir=str(scratch_root)))
    copy = workdir / "repo"
    try:
        shutil.copytree(source_repo, copy, ignore=copy_ignore)
        link_dependencies(source_repo, copy)
        target = resolve_inside(copy, mutant["file"])
        if target.is_symlink():
            return {
                "status": "error",
                "reason": "symlink_target",
                "output_tail": "Refused to write through a symlink.",
            }
        target.write_text(mutant["_mutated_source"], encoding="utf-8")
        cmd = mutant_command(adapter, copy)
        result = sandbox.run(cmd, copy, timeout, test_env(copy), cancel_event)
        if result.cancelled:
            raise CancelledError()
        if result.timed_out:
            return {
                "status": "timeout",
                "reason": "timeout",
                "output_tail": f"Timed out after {timeout}s.",
            }
        if result.code == 0:
            return {
                "status": "survived",
                "reason": "tests_passed",
                "output_tail": tail(result.output, 600),
            }
        if result.code == 1:
            return {
                "status": "killed",
                "reason": "tests_failed",
                "output_tail": tail(result.output, 600),
            }
        return {
            "status": "error",
            "reason": f"runner_exit_{result.code}",
            "output_tail": tail(result.output, 600),
        }
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
