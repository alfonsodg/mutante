import shutil
import subprocess
from pathlib import Path

from app import diff_filter, mutator, runner

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "mutante-demo"


def test_parse_changed_lines_maps_added_ranges():
    diff = (
        "diff --git a/pkg/mod.py b/pkg/mod.py\n"
        "--- a/pkg/mod.py\n"
        "+++ b/pkg/mod.py\n"
        "@@ -1,0 +2,2 @@\n"
        "+def extra(x):\n"
        "+    return x > 5\n"
        "diff --git a/other.py b/other.py\n"
        "--- a/other.py\n"
        "+++ /dev/null\n"
        "@@ -1 +0,0 @@\n"
    )
    changed = diff_filter.parse_changed_lines(diff)
    assert changed == {"pkg/mod.py": {2, 3}}


def _init_git_repo(repo: Path) -> str:
    def git(*args: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip()

    git("init", "-q")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    git("config", "core.hooksPath", "/dev/null")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    return git("rev-parse", "HEAD")


def test_changed_lines_since_git_repo(tmp_path):
    repo = tmp_path / "repo"
    shutil.copytree(SAMPLE, repo)
    base = _init_git_repo(repo)
    pricing = repo / "pricing.py"
    pricing.write_text(
        pricing.read_text(encoding="utf-8") + "\n\ndef extra(x):\n    return x > 5\n",
        encoding="utf-8",
    )
    changed = diff_filter.changed_lines_since(repo, base)
    assert "pricing.py" in changed
    total_lines = len(pricing.read_text(encoding="utf-8").splitlines())
    assert total_lines in changed["pricing.py"]


def test_mutator_filters_changed_lines(tmp_path):
    (tmp_path / "mod.py").write_text(
        "def f(x):\n    return x > 1\n\ndef g(y):\n    return y < 10\n",
        encoding="utf-8",
    )
    stats: dict[str, int] = {}
    filtered = mutator.generate_mutants(
        tmp_path,
        max_mutants=10,
        changed_lines={"mod.py": {2}},
        stats=stats,
    )
    assert filtered
    assert all(m["line"] == 2 for m in filtered)
    assert stats["skipped_by_diff"] >= 1


def test_incremental_run_without_changes_returns_zero(tmp_path):
    repo = tmp_path / "repo"
    shutil.copytree(SAMPLE, repo)
    base = _init_git_repo(repo)
    updates = []
    result = runner.analyze(
        url=None,
        local_path=repo,
        changed_since=base,
        progress=lambda *args: updates.append(args),
        max_mutants=5,
        timeout_per_mutant=5,
        synth_enabled=False,
    )
    summary = result["summary"]
    assert summary["total"] == 0
    assert summary["score"] == 100
    assert "No mutable changes" in summary["verdict"]
    assert result["incremental"]["enabled"] is True
    assert result["incremental"]["base_ref"] == base
    assert "Incremental" in result["markdown_report"]
    assert updates[-1][0] == "done"
