import os
import shutil
from pathlib import Path

from app import dependencies, execution
from app.adapters.javascript_adapter import JavaScriptAdapter
from app.adapters.python_adapter import PythonAdapter
from app.sandbox import RunResult


def test_python_requirements_plan_and_install(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("requests==2.32.3\n# comment\n", encoding="utf-8")
    calls = []

    def fake_run(self, cmd, cwd, timeout, env=None, cancel_event=None):
        calls.append((list(cmd), Path(cwd), env or {}))
        target = repo / ".mutante-deps"
        target.mkdir()
        (target / "installed.py").write_text("VALUE = 1\n", encoding="utf-8")
        return RunResult(0, "ok")

    monkeypatch.setattr(dependencies.LocalSandbox, "run", fake_run)
    warnings = []
    meta = dependencies.install_dependencies(repo, PythonAdapter(), warnings=warnings)
    assert meta["installed"] is True
    assert meta["manager"] == "pip"
    assert meta["manifest"] == "requirements.txt"
    assert warnings == []
    cmd, cwd, env = calls[0]
    assert cwd == repo
    assert "--target" in cmd
    assert "--only-binary=:all:" in cmd
    assert "-r" in cmd and str(repo / "requirements.txt") in cmd
    assert "FIREWORKS_API_KEY" not in env
    assert "GITHUB_TOKEN" not in env
    assert (repo / ".mutante-deps").is_dir()


def test_pyproject_dependencies_are_installed(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["httpx>=0.27"]\n',
        encoding="utf-8",
    )
    calls = []

    def fake_run(self, cmd, cwd, timeout, env=None, cancel_event=None):
        calls.append(list(cmd))
        (repo / ".mutante-deps").mkdir()
        return RunResult(0, "ok")

    monkeypatch.setattr(dependencies.LocalSandbox, "run", fake_run)
    meta = dependencies.install_dependencies(repo, PythonAdapter())
    assert meta["installed"] is True
    assert meta["manifest"] == "pyproject.toml"
    assert "httpx>=0.27" in calls[0]


def test_python_install_skips_when_disabled_or_already_present(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("requests\n", encoding="utf-8")
    disabled = dependencies.install_dependencies(repo, PythonAdapter(), enabled=False)
    assert disabled["skipped"] == "disabled"
    assert disabled["installed"] is False
    (repo / ".mutante-deps").mkdir()
    already = dependencies.install_dependencies(repo, PythonAdapter())
    assert already["skipped"] == "dependencies already installed"
    assert already["installed"] is False


def test_install_failure_warns_and_continues(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("missing-package-xyz\n", encoding="utf-8")
    monkeypatch.setattr(
        dependencies.LocalSandbox,
        "run",
        lambda self, cmd, cwd, timeout, env=None, cancel_event=None: RunResult(
            1, "ERROR: no matching distribution"
        ),
    )
    warnings = []
    meta = dependencies.install_dependencies(repo, PythonAdapter(), warnings=warnings)
    assert meta["installed"] is False
    assert meta["warning"]
    assert warnings and "Dependency installation" in warnings[0]
    assert "no matching distribution" in meta["output_tail"]


def test_javascript_npm_plan_and_install(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text('{"devDependencies": {"jest": "^29.0.0"}}', encoding="utf-8")
    calls = []

    def fake_run(self, cmd, cwd, timeout, env=None, cancel_event=None):
        calls.append(list(cmd))
        (repo / "node_modules").mkdir()
        return RunResult(0, "ok")

    monkeypatch.setattr(dependencies.shutil, "which", lambda name: "/usr/bin/npm")
    monkeypatch.setattr(dependencies.LocalSandbox, "run", fake_run)
    meta = dependencies.install_dependencies(repo, JavaScriptAdapter())
    assert meta["installed"] is True
    assert meta["manager"] == "npm"
    assert meta["manifest"] == "package.json"
    assert calls[0][0] == "/usr/bin/npm"
    assert "--ignore-scripts" in calls[0]
    assert "--no-audit" in calls[0]
    assert "--no-fund" in calls[0]


def test_javascript_without_dependencies_is_skipped(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text('{"name": "demo", "type": "module"}', encoding="utf-8")
    meta = dependencies.install_dependencies(repo, JavaScriptAdapter())
    assert meta["installed"] is False
    assert meta["skipped"] == "no dependency manifest"


def test_dependency_dirs_are_visible_in_test_env_and_copies(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    deps = repo / ".mutante-deps"
    deps.mkdir()
    (deps / "depmod.py").write_text("VALUE = 7\n", encoding="utf-8")
    modules = repo / "node_modules"
    (modules / "pkg").mkdir(parents=True)
    (modules / "pkg" / "index.js").write_text("export default 1;\n", encoding="utf-8")
    env = execution.test_env(repo)
    assert str(repo) in env["PYTHONPATH"]
    assert str(deps) in env["PYTHONPATH"]
    assert env["PYTHONPATH"].split(os.pathsep) == [str(repo), str(deps)]

    copy = tmp_path / "copy"
    copy.mkdir()
    execution.link_dependencies(repo, copy)
    assert (copy / ".mutante-deps" / "depmod.py").read_text(encoding="utf-8") == "VALUE = 7\n"
    assert (copy / "node_modules" / "pkg" / "index.js").is_file()
    shutil.rmtree(copy)
