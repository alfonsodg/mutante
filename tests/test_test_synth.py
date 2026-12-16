import shutil
from pathlib import Path

from app import mutator, test_synth
from app.sandbox import LocalSandbox

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "mutante-demo"


def _copy_sample(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    shutil.copytree(SAMPLE, repo)
    return repo


def test_synthesize_verifies_boundary_killing_test(tmp_path):
    repo = _copy_sample(tmp_path)
    mutants = mutator.generate_mutants(repo, max_mutants=50)
    boundary = next(m for m in mutants if m["before"] == "days > 30" and m["after"] == "days >= 30")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    result = test_synth.synthesize_test(repo, boundary, LocalSandbox(), scratch, timeout=10)
    assert result["test_verified"] is True
    verification = result["test_verification"]
    assert verification["passed_on_original"] is True
    assert verification["failed_on_mutant"] is True
    assert verification["reason"] == "verified"
    assert "def test_kills_apply_discount_line_13" in result["suggested_test"]
    assert "apply_discount(*[100, 30])" in result["suggested_test"]


def test_verify_test_candidate_accepts_killing_and_rejects_passing(tmp_path):
    repo = _copy_sample(tmp_path)
    mutants = mutator.generate_mutants(repo, max_mutants=50)
    boundary = next(m for m in mutants if m["before"] == "days > 30" and m["after"] == "days >= 30")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    good = (
        "from pricing import apply_discount\n\n\n"
        "def test_day_30():\n    assert apply_discount(100, 30) == 100.0\n"
    )
    verified = test_synth.verify_test_candidate(
        repo, boundary, good, LocalSandbox(), scratch, timeout=10
    )
    assert verified["passed_on_original"] is True
    assert verified["failed_on_mutant"] is True
    assert verified["reason"] == "verified"

    weak = (
        "from pricing import apply_discount\n\n\n"
        "def test_loyal():\n    assert apply_discount(100, 45) == 90.0\n"
    )
    rejected = test_synth.verify_test_candidate(
        repo, boundary, weak, LocalSandbox(), scratch, timeout=10
    )
    assert rejected["passed_on_original"] is True
    assert rejected["failed_on_mutant"] is False
    assert "also passed" in rejected["reason"]


def test_synthesize_verifies_non_compare_killing_test(tmp_path):
    repo = _copy_sample(tmp_path)
    mutants = mutator.generate_mutants(repo, max_mutants=50)
    other = next(m for m in mutants if m["operator"] == "binop")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    result = test_synth.synthesize_test(repo, other, LocalSandbox(), scratch, timeout=10)
    assert result["test_verified"] is True
    assert result["test_verification"]["reason"] == "verified"


def test_synthesize_falls_back_without_call_template(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    (repo / "test_mod.py").write_text("def test_placeholder():\n    assert True\n", encoding="utf-8")
    mutants = mutator.generate_mutants(repo, max_mutants=10)
    mutant = next(m for m in mutants if m["operator"] == "binop")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    result = test_synth.synthesize_test(repo, mutant, LocalSandbox(), scratch, timeout=5)
    assert result["test_verified"] is False
    assert "no call template" in result["test_verification"]["reason"]


def test_synthesize_rejects_candidate_that_passes_on_both(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text("def f(x):\n    _ = x >= 2\n    return 1\n", encoding="utf-8")
    (repo / "test_mod.py").write_text(
        "from mod import f\n\ndef test_ok():\n    assert f(3)\n", encoding="utf-8"
    )
    mutants = mutator.generate_mutants(repo, max_mutants=10)
    mutant = next(m for m in mutants if m["operator"] == "compare")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    result = test_synth.synthesize_test(repo, mutant, LocalSandbox(), scratch, timeout=10)
    assert result["test_verified"] is False
    assert result["test_verification"]["passed_on_original"] is True
    assert result["test_verification"]["failed_on_mutant"] is False
    assert "also passed" in result["test_verification"]["reason"]


def test_synthesize_unparseable_file_falls_back(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text("def f(x):\n    return x > 1\n", encoding="utf-8")
    mutant = {
        "id": "M1",
        "file": "missing.py",
        "line": 2,
        "operator": "compare",
        "before": "x > 1",
        "after": "x >= 1",
    }
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    result = test_synth.synthesize_test(repo, mutant, LocalSandbox(), scratch, timeout=5)
    assert result["test_verified"] is False
    assert "parse" in result["test_verification"]["reason"]
