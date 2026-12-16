"""Optional dependency bootstrap for Python and JavaScript repositories."""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
import tomllib
from pathlib import Path
from typing import Any

from .adapters.base import LanguageAdapter
from .config import env_bool, env_int
from .errors import CancelledError
from .sandbox import LocalSandbox
from .security import redact_secrets

PY_DEPS_DIR = ".mutante-deps"
INSTALL_KEEP_ENV = {
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "ALL_PROXY",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "XDG_CONFIG_HOME",
    "XDG_CACHE_HOME",
}


def _install_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in INSTALL_KEEP_ENV}
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env["PIP_NO_INPUT"] = "1"
    env["NPM_CONFIG_UPDATE_NOTIFIER"] = "false"
    return env


def _pip_base() -> list[str]:
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--quiet",
        "--disable-pip-version-check",
        "--no-input",
    ]
    if env_bool("MUTANTE_PIP_BINARY_ONLY", True):
        cmd.append("--only-binary=:all:")
    return cmd


def _python_plan(repo: Path) -> dict[str, Any] | None:
    deps_dir = repo / PY_DEPS_DIR
    if deps_dir.is_dir():
        return {
            "manager": "pip",
            "target": PY_DEPS_DIR,
            "already": True,
        }
    requirements = repo / "requirements.txt"
    if requirements.is_file():
        try:
            lines = [
                line.strip()
                for line in requirements.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.strip().startswith("#")
            ]
        except (OSError, UnicodeDecodeError):
            lines = []
        if lines:
            return {
                "manager": "pip",
                "manifest": "requirements.txt",
                "target": PY_DEPS_DIR,
                "cmd": [*_pip_base(), "--target", str(deps_dir), "-r", str(requirements)],
            }
    pyproject = repo / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            data = {}
        dependencies = (data.get("project") or {}).get("dependencies") or []
        if isinstance(dependencies, list) and dependencies:
            specs = [str(item) for item in dependencies if str(item).strip()]
            if specs:
                return {
                    "manager": "pip",
                    "manifest": "pyproject.toml",
                    "target": PY_DEPS_DIR,
                    "cmd": [*_pip_base(), "--target", str(deps_dir), *specs],
                }
    return None


def _javascript_plan(repo: Path) -> dict[str, Any] | None:
    if (repo / "node_modules").is_dir():
        return {
            "manager": "npm",
            "target": "node_modules",
            "already": True,
        }
    package = repo / "package.json"
    if not package.is_file():
        return None
    try:
        data = json.loads(package.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
    if not deps:
        return None
    npm = shutil.which("npm")
    if not npm:
        return {
            "manager": "npm",
            "manifest": "package.json",
            "target": "node_modules",
            "error": "npm is not installed",
        }
    return {
        "manager": "npm",
        "manifest": "package.json",
        "target": "node_modules",
        "cmd": [
            npm,
            "install",
            "--ignore-scripts",
            "--no-audit",
            "--no-fund",
            "--no-progress",
        ],
    }


def detect_dependency_plan(repo: Path, adapter: LanguageAdapter) -> dict[str, Any] | None:
    if adapter.name == "python":
        return _python_plan(repo)
    if adapter.name == "javascript":
        return _javascript_plan(repo)
    return None


def install_dependencies(
    repo: Path,
    adapter: LanguageAdapter,
    cancel_event: threading.Event | None = None,
    warnings: list[str] | None = None,
    enabled: bool | None = None,
) -> dict[str, Any]:
    """Install missing dependencies into the repo checkout; best-effort."""
    if enabled is None:
        enabled = env_bool("MUTANTE_INSTALL_DEPS", True)
    meta: dict[str, Any] = {
        "enabled": bool(enabled),
        "manager": None,
        "manifest": None,
        "installed": False,
        "skipped": None,
        "duration_s": 0.0,
        "warning": None,
    }
    if not enabled:
        meta["skipped"] = "disabled"
        return meta
    plan = detect_dependency_plan(repo, adapter)
    if plan is None:
        meta["skipped"] = "no dependency manifest"
        return meta
    meta["manager"] = plan.get("manager")
    meta["manifest"] = plan.get("manifest")
    if plan.get("already"):
        meta["skipped"] = "dependencies already installed"
        return meta
    if plan.get("error"):
        warning = f"Dependency installation skipped: {plan['error']}."
        meta["warning"] = warning
        meta["skipped"] = "installer unavailable"
        if warnings is not None:
            warnings.append(warning)
        return meta
    started = time.monotonic()
    timeout = env_int("MUTANTE_INSTALL_TIMEOUT", 120, 5, 600)
    result = LocalSandbox().run(
        plan["cmd"],
        repo,
        timeout,
        _install_env(),
        cancel_event,
    )
    meta["duration_s"] = round(time.monotonic() - started, 2)
    if result.cancelled:
        raise CancelledError()
    target = repo / plan["target"]
    if result.timed_out or result.code != 0 or not target.exists():
        detail = redact_secrets((result.output or "").strip())[-400:]
        reason = "timed out" if result.timed_out else f"exited with {result.code}"
        warning = (
            f"Dependency installation with {plan['manager']} {reason}; "
            "continuing without installing dependencies."
        )
        meta["warning"] = warning
        meta["output_tail"] = detail
        meta["skipped"] = "installation failed"
        if warnings is not None:
            warnings.append(warning)
        return meta
    meta["installed"] = True
    return meta
