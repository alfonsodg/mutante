"""Execution sandbox backends: local subprocess and Docker container."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import env_bool, env_int, env_str
from .errors import AnalysisError
from .security import redact_secrets


@dataclass
class RunResult:
    code: int
    output: str
    timed_out: bool = False
    cancelled: bool = False


def _tail(text: str, limit: int = 1200) -> str:
    text = redact_secrets((text or "").strip())
    if len(text) <= limit:
        return text
    return "…" + text[-limit:]


class BaseSandbox:
    name = "base"

    def run(
        self,
        cmd: list[str],
        cwd: Path,
        timeout: int,
        env: dict[str, str] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> RunResult:
        raise NotImplementedError

    def describe(self) -> dict[str, Any]:
        raise NotImplementedError


def _best_effort_limits(pid: int, apply_memory: bool = True) -> None:
    """Apply OS resource limits to a spawned process when supported."""
    if not env_bool("MUTANTE_LOCAL_LIMITS", True):
        return
    try:
        import resource  # noqa: PLC0415
    except ImportError:
        return
    memory = env_int("MUTANTE_LOCAL_MEMORY_MB", 1024, 64, 16384) * 1024 * 1024
    cpu = env_int("MUTANTE_LOCAL_CPU_SECONDS", 60, 1, 3600)
    fsize = env_int("MUTANTE_LOCAL_FSIZE_MB", 64, 1, 2048) * 1024 * 1024
    limits = [(resource.RLIMIT_CPU, cpu), (resource.RLIMIT_FSIZE, fsize)]
    if apply_memory:
        # RLIMIT_AS caps virtual address space; Node/V8 reserves large ranges
        # and fails to start under a small AS limit, so only apply it to Python.
        limits.insert(0, (resource.RLIMIT_AS, memory))
    for limit, value in limits:
        try:
            resource.prlimit(pid, limit, (value, value))
        except (OSError, ValueError, AttributeError):
            continue


class LocalSandbox(BaseSandbox):
    name = "local"

    def run(
        self,
        cmd: list[str],
        cwd: Path,
        timeout: int,
        env: dict[str, str] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> RunResult:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
            start_new_session=True,
        )
        executable = Path(cmd[0]).name.lower() if cmd else ""
        _best_effort_limits(proc.pid, apply_memory=executable.startswith("python"))
        deadline = time.monotonic() + timeout
        chunks: list[str] = []
        while True:
            if cancel_event is not None and cancel_event.is_set():
                self._kill(proc)
                out, _ = proc.communicate()
                chunks.append(out or "")
                return RunResult(-9, redact_secrets("".join(chunks)), cancelled=True)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._kill(proc)
                out, _ = proc.communicate()
                chunks.append(out or "")
                return RunResult(-9, redact_secrets("".join(chunks)), timed_out=True)
            try:
                out, _ = proc.communicate(timeout=min(0.25, remaining))
                chunks.append(out or "")
                return RunResult(proc.returncode, redact_secrets("".join(chunks)))
            except subprocess.TimeoutExpired:
                continue

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            try:
                proc.kill()
            except ProcessLookupError:
                pass

    def describe(self) -> dict[str, Any]:
        return {
            "backend": "local",
            "network": "host",
            "limits": {
                "timeout_s": None,
                "memory_mb": env_int("MUTANTE_LOCAL_MEMORY_MB", 1024),
                "cpu_seconds": env_int("MUTANTE_LOCAL_CPU_SECONDS", 60),
            },
        }


class DockerSandbox(BaseSandbox):
    name = "docker"

    def __init__(self, image: str | None = None) -> None:
        self.image = image or env_str("MUTANTE_SANDBOX_IMAGE", "mutante-sandbox:0.2.0")
        self._image_checked = False
        self._lock = threading.Lock()

    def _docker_env(self) -> dict[str, str]:
        keep = ["PATH", "HOME", "DOCKER_HOST", "DOCKER_CONFIG", "XDG_RUNTIME_DIR"]
        return {k: v for k, v in os.environ.items() if k in keep}

    def ensure_image(self) -> None:
        with self._lock:
            if self._image_checked:
                return
            if shutil.which("docker") is None:
                raise AnalysisError("Docker sandbox requested but the docker CLI is not installed.")
            inspect = subprocess.run(
                ["docker", "image", "inspect", self.image],
                capture_output=True,
                text=True,
                timeout=20,
            )
            if inspect.returncode != 0:
                dockerfile = Path(__file__).resolve().parent.parent / "Dockerfile.sandbox"
                if not dockerfile.exists():
                    raise AnalysisError(
                        "Docker sandbox image is missing and Dockerfile.sandbox was not found."
                    )
                build = subprocess.run(
                    [
                        "docker",
                        "build",
                        "-f",
                        str(dockerfile),
                        "-t",
                        self.image,
                        str(dockerfile.parent),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=300,
                )
                if build.returncode != 0:
                    raise AnalysisError(
                        "Could not build the Docker sandbox image.",
                        _tail(build.stdout + "\n" + build.stderr),
                    )
            self._image_checked = True

    def _container_cmd(self, cmd: list[str]) -> list[str]:
        translated = list(cmd)
        if translated and translated[0] == sys.executable:
            translated[0] = "python"
        return translated

    def run(
        self,
        cmd: list[str],
        cwd: Path,
        timeout: int,
        env: dict[str, str] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> RunResult:
        self.ensure_image()
        name = f"mutante-{uuid.uuid4().hex[:12]}"
        memory = env_str("MUTANTE_DOCKER_MEMORY", "512m")
        cpus = env_str("MUTANTE_DOCKER_CPUS", "1")
        pids = env_int("MUTANTE_DOCKER_PIDS", 128)
        uid = os.getuid() if hasattr(os, "getuid") else 1000
        gid = os.getgid() if hasattr(os, "getgid") else 1000
        docker_cmd = [
            "docker",
            "run",
            "--rm",
            "--name",
            name,
            "--network",
            "none",
            "--memory",
            memory,
            "--memory-swap",
            memory,
            "--cpus",
            cpus,
            "--pids-limit",
            str(pids),
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "--security-opt",
            "no-new-privileges",
            "--user",
            f"{uid}:{gid}",
            "-v",
            f"{cwd.resolve()}:/workspace:rw",
            "-w",
            "/workspace",
            "-e",
            "PYTHONPATH=/workspace:/workspace/.mutante-deps",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
            self.image,
            *self._container_cmd(cmd),
        ]
        proc = subprocess.Popen(
            docker_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=self._docker_env(),
            start_new_session=True,
        )
        deadline = time.monotonic() + timeout
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    self._kill_container(proc, name)
                    out, _ = proc.communicate()
                    return RunResult(-9, redact_secrets(out or ""), cancelled=True)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._kill_container(proc, name)
                    out, _ = proc.communicate()
                    return RunResult(-9, redact_secrets(out or ""), timed_out=True)
                try:
                    out, _ = proc.communicate(timeout=min(0.25, remaining))
                    return RunResult(proc.returncode, redact_secrets(out or ""))
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if proc.poll() is None:
                self._kill_container(proc, name)

    @staticmethod
    def _kill_container(proc: subprocess.Popen, name: str) -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        try:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            pass

    def describe(self) -> dict[str, Any]:
        return {
            "backend": "docker",
            "network": "none",
            "limits": {
                "memory": env_str("MUTANTE_DOCKER_MEMORY", "512m"),
                "cpus": env_str("MUTANTE_DOCKER_CPUS", "1"),
                "pids": env_int("MUTANTE_DOCKER_PIDS", 128),
            },
        }


_sandbox: BaseSandbox | None = None
_sandbox_lock = threading.Lock()


def get_sandbox(backend: str | None = None) -> BaseSandbox:
    global _sandbox
    selected = (backend or env_str("MUTANTE_SANDBOX", "local")).strip().lower()
    with _sandbox_lock:
        if _sandbox is not None and _sandbox.name == selected:
            return _sandbox
        if selected == "docker":
            _sandbox = DockerSandbox()
        elif selected == "local":
            _sandbox = LocalSandbox()
        else:
            raise AnalysisError("Unknown sandbox backend. Use 'local' or 'docker'.")
        return _sandbox


def reset_sandbox() -> None:
    global _sandbox
    with _sandbox_lock:
        _sandbox = None
