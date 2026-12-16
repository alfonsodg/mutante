from app import runner
from app.sandbox import RunResult


class FakeSandbox:
    def __init__(self, result):
        self.result = result

    def run(self, cmd, cwd, timeout, env=None, cancel_event=None):
        return self.result


def test_collect_coverage_non_python_warns(tmp_path):
    class JSAdapter:
        name = "javascript"

    covered, warning = runner._collect_coverage(  # noqa: SLF001
        tmp_path,
        JSAdapter(),
        FakeSandbox(RunResult(0, "")),
        5,
        tmp_path,
        None,
    )
    assert covered is None
    assert "only supported for Python" in warning


def test_collect_coverage_failure_falls_back(tmp_path):
    class PyAdapter:
        name = "python"

    covered, warning = runner._collect_coverage(  # noqa: SLF001
        tmp_path,
        PyAdapter(),
        FakeSandbox(RunResult(1, "coverage failed")),
        5,
        tmp_path,
        None,
    )
    assert covered is None
    assert "Coverage run failed" in warning


def test_collect_coverage_parses_json(tmp_path):
    import json

    class PyAdapter:
        name = "python"

    class WritingSandbox:
        def run(self, cmd, cwd, timeout, env=None, cancel_event=None):
            if "json" in cmd:
                out = cmd[cmd.index("-o") + 1]
                with open(out, "w", encoding="utf-8") as handle:
                    json.dump(
                        {
                            "files": {
                                "./pricing.py": {"executed_lines": [13, 14]},
                                "src/pkg/mod.py": {"executed_lines": [1]},
                            }
                        },
                        handle,
                    )
            return RunResult(0, "")

    covered, warning = runner._collect_coverage(  # noqa: SLF001
        tmp_path,
        PyAdapter(),
        WritingSandbox(),
        5,
        tmp_path,
        None,
    )
    assert warning is None
    assert covered["pricing.py"] == {13, 14}
    assert covered["src/pkg/mod.py"] == {1}


def test_runner_with_coverage_enabled_reports_metadata(monkeypatch):
    monkeypatch.setattr(
        runner,
        "_collect_coverage",
        lambda *args, **kwargs: ({"pricing.py": {13}}, None),
    )
    result = runner.analyze(
        url=None,
        progress=lambda *a: None,
        sample=True,
        max_mutants=2,
        timeout_per_mutant=10,
        synth_enabled=False,
        use_coverage=True,
    )
    assert result["coverage"]["enabled"] is True
    assert result["coverage"]["available"] is True
    assert result["coverage"]["covered_lines"] == 1
    assert result["coverage"]["skipped_by_coverage"] >= 1
    assert result["settings"]["use_coverage"] is True


def test_runner_with_coverage_warning(monkeypatch):
    monkeypatch.setattr(
        runner,
        "_collect_coverage",
        lambda *args, **kwargs: (None, "coverage unavailable"),
    )
    result = runner.analyze(
        url=None,
        progress=lambda *a: None,
        sample=True,
        max_mutants=2,
        timeout_per_mutant=10,
        synth_enabled=False,
        use_coverage=True,
    )
    assert result["coverage"]["available"] is False
    assert "coverage unavailable" in result["warnings"]
