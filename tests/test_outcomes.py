from pathlib import Path

import pytest

from app import execution, runner
from app.adapters.python_adapter import PythonAdapter
from app.errors import AnalysisError
from app.sandbox import RunResult

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "mutante-demo"


class _SequenceSandbox:
    name = "fake"

    def __init__(self, results):
        self.results = list(results)
        self.calls = 0

    def run(self, cmd, cwd, timeout, env=None, cancel_event=None):
        self.calls += 1
        if not self.results:
            return RunResult(1, "fail")
        return self.results.pop(0)

    def describe(self):
        return {"backend": "fake", "network": "none"}


def test_run_baseline_retries_flaky_once(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    fake = _SequenceSandbox([RunResult(1, "boom"), RunResult(0, "ok")])
    with pytest.raises(AnalysisError, match="flaky"):
        runner.run_baseline(repo, PythonAdapter(), 5, fake)
    assert fake.calls == 2


def test_run_baseline_reports_attempts_on_success(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    fake = _SequenceSandbox([RunResult(0, "ok")])
    baseline = runner.run_baseline(repo, PythonAdapter(), 5, fake)
    assert baseline["passed"] is True
    assert baseline["attempts"] == 1


def test_execution_timeout_and_runner_error_are_not_killed(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text("x = 1\n", encoding="utf-8")
    mutant = {"id": "M1", "file": "mod.py", "_mutated_source": "x = 2\n"}
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    adapter = PythonAdapter()

    timeout_sandbox = _SequenceSandbox([RunResult(-9, "slow", timed_out=True)])
    outcome = execution.run_mutant(repo, mutant, 1, scratch, timeout_sandbox, adapter, None)
    assert outcome["status"] == "timeout"

    error_sandbox = _SequenceSandbox([RunResult(2, "internal error")])
    outcome = execution.run_mutant(repo, mutant, 1, scratch, error_sandbox, adapter, None)
    assert outcome["status"] == "error"
    assert outcome["reason"] == "runner_exit_2"


def test_runner_summary_separates_timeout_and_error(monkeypatch):
    outcomes = {
        "M1": {"status": "killed", "reason": "tests_failed", "output_tail": ""},
        "M2": {"status": "timeout", "reason": "timeout", "output_tail": ""},
        "M3": {"status": "error", "reason": "runner_exit_2", "output_tail": ""},
    }

    def fake_run_mutant(source_repo, mutant, *args, **kwargs):
        return outcomes[mutant["id"]]

    monkeypatch.setattr(runner, "_run_mutant", fake_run_mutant)
    result = runner.analyze(
        url=None,
        progress=lambda *args: None,
        sample=True,
        max_mutants=3,
        timeout_per_mutant=5,
        synth_enabled=False,
    )
    summary = result["summary"]
    assert summary["killed"] == 1
    assert summary["survived"] == 0
    assert summary["timeout"] == 1
    assert summary["error"] == 1
    assert summary["valid"] == 2
    assert summary["score"] == 50
    markdown = result["markdown_report"]
    assert "Outcomes" in markdown
    assert "Timeout mutants" in markdown
    assert "Error mutants" in markdown


def test_sample_repo_is_copied_to_temp_workdir(monkeypatch):
    import tempfile

    seen = {}

    class FakeDockerSandbox:
        name = "docker"

        def run(self, cmd, cwd, timeout, env=None, cancel_event=None):
            seen["cwd"] = Path(cwd)
            return RunResult(0, "ok")

        def describe(self):
            return {"backend": "docker", "network": "none"}

    monkeypatch.setattr(runner, "get_sandbox", lambda backend=None: FakeDockerSandbox())
    monkeypatch.setattr(
        runner,
        "_run_mutant",
        lambda *args, **kwargs: {
            "status": "killed",
            "reason": "tests_failed",
            "output_tail": "",
        },
    )
    result = runner.analyze(
        url=None,
        progress=lambda *args: None,
        sample=True,
        max_mutants=1,
        timeout_per_mutant=5,
        synth_enabled=False,
    )
    assert result["summary"]["killed"] == 1
    assert seen["cwd"].name == "sample-repo"
    assert str(seen["cwd"]).startswith(tempfile.gettempdir())


def test_flaky_recheck_flags_warning(monkeypatch):
    class FlakySandbox:
        name = "fake"

        def __init__(self):
            self.calls = 0

        def run(self, cmd, cwd, timeout, env=None, cancel_event=None):
            self.calls += 1
            if self.calls == 1:
                return RunResult(0, "ok")
            return RunResult(1, "flaky failure")

        def describe(self):
            return {"backend": "fake", "network": "none"}

    fake = FlakySandbox()
    monkeypatch.setattr(runner, "get_sandbox", lambda backend=None: fake)
    monkeypatch.setenv("MUTANTE_FLAKY_CHECK", "1")
    result = runner.analyze(
        url=None,
        progress=lambda *args: None,
        sample=True,
        max_mutants=1,
        timeout_per_mutant=5,
        synth_enabled=False,
    )
    assert result["flaky"]["checked"] is True
    assert result["flaky"]["suspected"] is True
    assert any("flaky" in warning.lower() for warning in result["warnings"])
