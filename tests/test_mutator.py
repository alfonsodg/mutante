from pathlib import Path

from app import mutator


def test_generates_expected_operators(tmp_path: Path):
    source = """
def classify(age, score):
    if age >= 18 and score > 50:
        return 1
    if not age:
        return 0
    return age + score
"""
    (tmp_path / "rules.py").write_text(source, encoding="utf-8")
    mutants = mutator.generate_mutants(tmp_path, max_mutants=50)
    operators = {m["operator"] for m in mutants}
    assert {"compare", "boolop", "binop", "constant", "not", "return"} <= operators
    assert any(m["before"] == "age >= 18" and m["after"] == "age > 18" for m in mutants)
    assert any(
        m["before"] == "score > 50" and m["after"] == "score >= 50" for m in mutants
    )
    assert any(
        m["before"] == "age >= 18 and score > 50"
        and m["after"] == "age >= 18 or score > 50"
        for m in mutants
    )
    assert any(m["before"] == "not age" and m["after"] == "age" for m in mutants)


def test_skips_test_files_and_respects_cap(tmp_path: Path):
    (tmp_path / "lib.py").write_text(
        "def f(x):\n"
        + "".join(f"    x = x + {i}\n" for i in range(1, 15))
        + "    return x\n",
        encoding="utf-8",
    )
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_lib.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8"
    )
    mutants = mutator.generate_mutants(tmp_path, max_mutants=6)
    assert len(mutants) == 6
    assert all(not m["file"].startswith("tests/") for m in mutants)


def test_diff_and_apply_are_consistent(tmp_path: Path):
    source = "def is_adult(age):\n    return age >= 18\n"
    (tmp_path / "age.py").write_text(source, encoding="utf-8")
    mutants = mutator.generate_mutants(tmp_path, max_mutants=10)
    compare = next(m for m in mutants if m["operator"] == "compare")
    candidate = next(
        c
        for c in mutator._collect_file(tmp_path / "age.py", tmp_path, source)
        if c.operator == "compare"
    )
    mutated = mutator.apply_candidate(source, candidate)
    assert "age > 18" in mutated
    assert "-    return age >= 18" in compare["diff"]
    assert "+    return age > 18" in compare["diff"]
