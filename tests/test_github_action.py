import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = str(ROOT / "samples" / "mutante-demo")


def _load_action():
    spec = importlib.util.spec_from_file_location(
        "github_action_script", ROOT / "scripts" / "github_action.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_action_uses_action_path_and_declares_output():
    action = (ROOT / "action.yml").read_text(encoding="utf-8")
    assert 'pip install -e "${{ github.action_path }}"' in action
    assert 'python "${{ github.action_path }}/scripts/github_action.py"' in action
    assert "INPUT_OUTPUT: ${{ inputs.output }}" in action
    assert "  output:\n" in action


def test_action_missing_source_returns_error(monkeypatch):
    action = _load_action()
    monkeypatch.delenv("INPUT_URL", raising=False)
    monkeypatch.delenv("INPUT_PATH", raising=False)
    assert action.main() == 1


def test_action_runs_analysis_and_writes_outputs(tmp_path, monkeypatch):
    action = _load_action()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("INPUT_PATH", SAMPLE)
    monkeypatch.setenv("INPUT_FORMAT", "md")
    monkeypatch.setenv("INPUT_OUTPUT", "report.md")
    monkeypatch.setenv("INPUT_MAX_MUTANTS", "2")
    monkeypatch.setenv("INPUT_TIMEOUT", "10")
    monkeypatch.setenv("INPUT_MIN_SCORE", "0")
    monkeypatch.setenv("INPUT_OPERATORS", "compare")
    monkeypatch.setenv("INPUT_COMMENT", "false")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "outputs.txt"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    monkeypatch.setenv("MUTANTE_QUIET", "1")
    code = action.main()
    assert code == 0
    assert (tmp_path / "report.md").read_text(encoding="utf-8").startswith("# Mutante report")
    outputs = (tmp_path / "outputs.txt").read_text(encoding="utf-8")
    assert "exit_code=0" in outputs
    assert "report_path=report.md" in outputs
    assert "score=" in outputs
    assert "Mutante report" in (tmp_path / "summary.md").read_text(encoding="utf-8")
    payload = json.loads((tmp_path / "mutante-report.json").read_text(encoding="utf-8"))
    assert payload["summary"]["total"] == 2


def test_action_gate_failure_and_comment(tmp_path, monkeypatch):
    action = _load_action()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("INPUT_PATH", SAMPLE)
    monkeypatch.setenv("INPUT_FORMAT", "text")
    monkeypatch.setenv("INPUT_OUTPUT", "report.txt")
    monkeypatch.setenv("INPUT_MAX_MUTANTS", "1")
    monkeypatch.setenv("INPUT_OPERATORS", "compare")
    monkeypatch.setenv("INPUT_MIN_SCORE", "101")
    monkeypatch.setenv("INPUT_COMMENT", "true")
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"number": 7}}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("MUTANTE_QUIET", "1")
    calls = []
    from app import github_integration

    def fake_post(result, pr, dry_run=True, token=""):
        calls.append((pr, dry_run, token))
        return {"inline_comments": 0, "skipped_duplicates": False}

    monkeypatch.setattr(github_integration, "post_pr_review", fake_post)
    code = action.main()
    assert code == 2
    assert calls == [("owner/repo#7", False, "test-token")]


def test_action_comment_warns_without_pr_context(tmp_path, monkeypatch, capsys):
    action = _load_action()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("INPUT_PATH", SAMPLE)
    monkeypatch.setenv("INPUT_FORMAT", "text")
    monkeypatch.setenv("INPUT_OUTPUT", "report.txt")
    monkeypatch.setenv("INPUT_MAX_MUTANTS", "1")
    monkeypatch.setenv("INPUT_OPERATORS", "compare")
    monkeypatch.setenv("INPUT_MIN_SCORE", "0")
    monkeypatch.setenv("INPUT_COMMENT", "true")
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    monkeypatch.setenv("MUTANTE_QUIET", "1")
    assert action.main() == 0
    assert "no PR context" in capsys.readouterr().err
