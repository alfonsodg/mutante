from pathlib import Path

from app import mutator, report


def _mutants(tmp_path: Path, source: str, max_mutants: int = 100):
    (tmp_path / "mod.py").write_text(source, encoding="utf-8")
    return mutator.generate_mutants(tmp_path, max_mutants=max_mutants)


def test_membership_identity_and_arithmetic_operators(tmp_path):
    source = """
def check(x, items):
    if x in items and x is not None:
        return x * 2
    return x / 2
"""
    mutants = _mutants(tmp_path, source)
    pairs = {(m["before"], m["after"]) for m in mutants}
    assert ("x in items", "x not in items") in pairs
    assert ("x is not None", "x is None") in pairs
    assert any(m["operator"] == "binop" and m["before"] == "x * 2" for m in mutants)
    assert any(m["operator"] == "binop" and m["before"] == "x / 2" for m in mutants)


def test_condition_loop_except_and_call_swap(tmp_path):
    source = """
def process(items):
    total = 0
    for item in items:
        if item > 0:
            total += item
        else:
            break
    try:
        total = max(total, 10)
    except ValueError:
        total = -1
    return total
"""
    mutants = _mutants(tmp_path, source)
    operators = {m["operator"] for m in mutants}
    assert {"condition", "loop_control", "except_swallow", "call_swap"} <= operators
    assert any(m["before"] == "max(total, 10)" and m["after"] == "min(total, 10)" for m in mutants)
    assert any(
        m["operator"] == "except_swallow" and m["after"].strip().endswith("pass") for m in mutants
    )


def test_augassign_ifexp_and_string_operators(tmp_path):
    source = '''
"""Module docstring is not mutated."""
def label(items, flag):
    """Inner docstring."""
    total = 0
    for item in items:
        total += item
    tag = "high" if flag else "low"
    return tag, total
'''
    mutants = _mutants(tmp_path, source)
    operators = {m["operator"] for m in mutants}
    assert {"augassign", "ifexp", "string"} <= operators
    assert any(
        m["operator"] == "augassign"
        and m["before"] == "total += item"
        and m["after"] == "total -= item"
        for m in mutants
    )
    ifexp = next(m for m in mutants if m["operator"] == "ifexp")
    assert "if flag else" in ifexp["after"]
    strings = [m for m in mutants if m["operator"] == "string"]
    assert strings
    assert all(m["after"] == '""' for m in strings)
    assert all("docstring" not in m["before"] for m in strings)
    for mutant in mutants:
        enriched = report.enrich_mutant(mutant)
        assert enriched["explanation"]
        assert enriched["confidence"] in {"high", "medium"}
        localized, _ = report.explain(mutant, locale="es")
        assert localized != enriched["explanation"] or mutant["operator"] not in {
            "augassign",
            "ifexp",
            "string",
        }


def test_operator_allowlist_and_coverage_filter(tmp_path):
    source = "def f(x):\n    if x > 2:\n        return x + 1\n    return x\n"
    (tmp_path / "mod.py").write_text(source, encoding="utf-8")
    only_compare = mutator.generate_mutants(tmp_path, max_mutants=50, operators={"compare"})
    assert only_compare
    assert {m["operator"] for m in only_compare} == {"compare"}

    stats = {}
    covered = {"mod.py": {2}}
    filtered = mutator.generate_mutants(
        tmp_path, max_mutants=50, covered_lines=covered, stats=stats
    )
    assert filtered
    assert all(m["line"] == 2 for m in filtered)
    assert stats["total_candidates"] >= len(filtered)
    assert stats["skipped_by_coverage"] >= 1


def test_equivalent_heuristic_for_none_annotated_function(tmp_path):
    source = "def log(msg) -> None:\n    return helper(msg)\n"
    mutants = _mutants(tmp_path, source)
    return_mutant = next(m for m in mutants if m["operator"] == "return")
    enriched = report.enrich_mutant(return_mutant)
    assert enriched["possible_equivalent"] is True
    assert "None" in enriched["equivalent_reason"]


def test_new_operator_explanations_and_tests(tmp_path):
    source = """
def f(items):
    try:
        return min(items)
    except ValueError:
        return 0
"""
    mutants = _mutants(tmp_path, source)
    for mutant in mutants:
        enriched = report.enrich_mutant(mutant)
        assert enriched["explanation"]
        assert "test_kills" in enriched["suggested_test"]
        assert enriched["confidence"] in {"high", "medium"}
