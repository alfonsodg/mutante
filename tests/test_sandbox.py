import shutil
import sys
import threading
import time

import pytest

from app import sandbox
from app.errors import AnalysisError


def test_local_sandbox_timeout_and_cancel(tmp_path):
    sb = sandbox.LocalSandbox()
    result = sb.run(
        [sys.executable, "-c", "import time; time.sleep(5)"],
        tmp_path,
        timeout=1,
    )
    assert result.timed_out is True
    assert result.code != 0

    event = threading.Event()
    threading.Timer(0.3, event.set).start()
    started = time.monotonic()
    result = sb.run(
        [sys.executable, "-c", "import time; time.sleep(5)"],
        tmp_path,
        timeout=10,
        cancel_event=event,
    )
    assert result.cancelled is True
    assert time.monotonic() - started < 4


def test_local_sandbox_output_and_env(tmp_path):
    sb = sandbox.LocalSandbox()
    result = sb.run(
        [sys.executable, "-c", "import os; print(os.environ.get('X'))"],
        tmp_path,
        timeout=10,
        env={"PATH": "/usr/bin:/bin", "X": "ok"},
    )
    assert result.code == 0
    assert "ok" in result.output
    assert sb.describe()["backend"] == "local"


def test_sandbox_selection_and_unknown(monkeypatch):
    sandbox.reset_sandbox()
    monkeypatch.setenv("MUTANTE_SANDBOX", "local")
    assert sandbox.get_sandbox().name == "local"
    with pytest.raises(AnalysisError):
        sandbox.get_sandbox("bogus")
    sandbox.reset_sandbox()


def test_docker_sandbox_builds_hardened_command(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/docker")
    calls = []

    class FakeProc:
        pid = 12345
        returncode = 0

        def communicate(self, timeout=None):
            return ("ok", None)

        def poll(self):
            return 0

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:2] == ["docker", "image"]:
            return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    def fake_popen(cmd, **kwargs):
        calls.append(cmd)
        return FakeProc()

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    monkeypatch.setattr(sandbox.subprocess, "Popen", fake_popen)
    sb = sandbox.DockerSandbox(image="mutante-sandbox:test")
    result = sb.run([sys.executable, "-m", "pytest"], tmp_path, timeout=5)
    assert result.code == 0
    docker_cmd = next(c for c in calls if c and c[0] == "docker" and c[1] == "run")
    joined = " ".join(docker_cmd)
    assert "--network none" in joined
    assert "--memory" in joined
    assert "--pids-limit" in joined
    assert "--read-only" in joined
    assert "--security-opt no-new-privileges" in joined
    assert "PYTHONPATH=/workspace:/workspace/.mutante-deps" in joined
    assert "python" in docker_cmd
    describe = sb.describe()
    assert describe["network"] == "none"


def _docker_daemon_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        result = sandbox.subprocess.run(["docker", "info"], capture_output=True, timeout=5)
        return result.returncode == 0
    except (OSError, sandbox.subprocess.TimeoutExpired):
        return False


@pytest.mark.skipif(not _docker_daemon_available(), reason="Docker daemon is not available")
def test_docker_sandbox_integration_blocks_network(tmp_path):
    sb = sandbox.DockerSandbox(image="mutante-sandbox:test")
    sb.ensure_image()
    script = "import socket\ns = socket.socket()\ns.settimeout(2)\ns.connect(('example.com', 80))\n"
    result = sb.run([sys.executable, "-c", script], tmp_path, timeout=15)
    assert result.code != 0


def test_local_sandbox_blocks_large_memory_write(tmp_path):
    sb = sandbox.LocalSandbox()
    script = (
        "import sys\n"
        "from pathlib import Path\n"
        "data = b'x' * (80 * 1024 * 1024)\n"
        "Path('big.bin').write_bytes(data)\n"
    )
    result = sb.run([sys.executable, "-c", script], tmp_path, timeout=10)
    assert result.code != 0
    assert (
        not (tmp_path / "big.bin").exists()
        or (tmp_path / "big.bin").stat().st_size < 80 * 1024 * 1024
    )
