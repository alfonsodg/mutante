from app import report, runner


def test_sample_repo_has_obvious_survivor():
    updates = []
    result = runner.analyze(
        url=None,
        progress=lambda *args: updates.append(args),
        max_mutants=20,
        timeout_per_mutant=10,
        sample=True,
    )
    summary = result["summary"]
    assert result["baseline"]["passed"] is True
    assert result["dependencies"]["skipped"] == "no dependency manifest"
    assert summary["total"] >= 10
    assert summary["survived"] >= 1
    assert 0 <= summary["score"] <= 100
    assert updates[-1][0] == "done"

    survivors = [m for m in result["mutants"] if m["status"] == "survived"]
    boundary = next(
        m
        for m in survivors
        if m["file"] == "pricing.py" and m["before"] == "days > 30" and m["after"] == "days >= 30"
    )
    assert boundary["explanation"]
    assert "test_kills" in boundary["suggested_test"]
    assert boundary["diff"].startswith("--- a/pricing.py")
    assert "+    if days >= 30:" in boundary["diff"]

    markdown = result["markdown_report"]
    assert "Surviving mutants" in markdown
    assert "days >= 30" in markdown


def test_ledger_sample_has_survivors_and_passes_baseline():
    from pathlib import Path

    ledger = Path(__file__).resolve().parent.parent / "samples" / "mutante-ledger"
    result = runner.analyze(
        url=None,
        local_path=ledger,
        progress=lambda *args: None,
        max_mutants=10,
        timeout_per_mutant=5,
        synth_enabled=False,
    )
    summary = result["summary"]
    assert result["baseline"]["passed"] is True
    assert summary["total"] >= 5
    assert summary["survived"] >= 1
    assert 0 <= summary["score"] <= 100


def test_enrich_sets_confidence_and_equivalent_flag():
    mutant = {
        "id": "M1",
        "file": "pricing.py",
        "line": 14,
        "operator": "compare",
        "before": "days > 30",
        "after": "days >= 30",
        "extra": {"from_op": ">", "to_op": ">="},
        "func_name": "apply_discount",
    }
    enriched = report.enrich_mutant(mutant)
    assert enriched["confidence"] == "high"
    assert enriched["possible_equivalent"] is False
    assert "boundary" in enriched["explanation"].lower()
