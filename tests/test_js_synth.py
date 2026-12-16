import shutil
from pathlib import Path

import pytest

from app import js_synth, test_synth
from app.adapters.javascript_adapter import JavaScriptAdapter
from app.sandbox import LocalSandbox

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "mutante-demo-js"


def _require_node():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")


def test_js_synthesize_verifies_boundary_killing_test(tmp_path):
    _require_node()
    repo = tmp_path / "repo"
    shutil.copytree(SAMPLE, repo)
    mutants = JavaScriptAdapter().generate_mutants(repo, max_mutants=50)
    boundary = next(m for m in mutants if m["operator"] == "compare" and m["line"] == 2)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    result = test_synth.synthesize_test(repo, boundary, LocalSandbox(), scratch, timeout=10)
    assert result["test_verified"] is True
    verification = result["test_verification"]
    assert verification["passed_on_original"] is True
    assert verification["failed_on_mutant"] is True
    assert verification["reason"] == "verified"
    assert 'from "node:test"' in result["suggested_test"]
    assert "applyDiscount(100, 30)" in result["suggested_test"]


def test_js_verify_candidate_accepts_killing_and_rejects_passing(tmp_path):
    _require_node()
    repo = tmp_path / "repo"
    shutil.copytree(SAMPLE, repo)
    mutants = JavaScriptAdapter().generate_mutants(repo, max_mutants=50)
    boundary = next(m for m in mutants if m["operator"] == "compare" and m["line"] == 2)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    good = (
        'import test from "node:test";\n'
        'import assert from "node:assert/strict";\n'
        'import { applyDiscount } from "./pricing.js";\n\n'
        'test("day 30", () => {\n  assert.equal(applyDiscount(100, 30), 100);\n});\n'
    )
    verified = test_synth.verify_test_candidate(
        repo, boundary, good, LocalSandbox(), scratch, timeout=10
    )
    assert verified["passed_on_original"] is True
    assert verified["failed_on_mutant"] is True
    assert verified["reason"] == "verified"

    weak = (
        'import test from "node:test";\n'
        'import assert from "node:assert/strict";\n'
        'import { applyDiscount } from "./pricing.js";\n\n'
        'test("loyal", () => {\n  assert.equal(applyDiscount(100, 45), 90);\n});\n'
    )
    rejected = test_synth.verify_test_candidate(
        repo, boundary, weak, LocalSandbox(), scratch, timeout=10
    )
    assert rejected["passed_on_original"] is True
    assert rejected["failed_on_mutant"] is False
    assert "also passed" in rejected["reason"]


def test_js_synthesize_falls_back_without_call_template(tmp_path):
    _require_node()
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "package.json").write_text('{"type": "module"}', encoding="utf-8")
    (repo / "mod.js").write_text(
        "export function f(x) {\n  if (x > 1) {\n    return x + 1;\n  }\n  return x;\n}\n",
        encoding="utf-8",
    )
    (repo / "mod.test.js").write_text(
        'import test from "node:test";\nimport assert from "node:assert/strict";\n'
        'import { f } from "./mod.js";\n\n'
        'test("ok", () => { const value = 1; assert.ok(f(value)); });\n',
        encoding="utf-8",
    )
    mutants = JavaScriptAdapter().generate_mutants(repo, max_mutants=50)
    target = next(m for m in mutants if m["operator"] == "binop")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    result = test_synth.synthesize_test(repo, target, LocalSandbox(), scratch, timeout=10)
    assert result["test_verified"] is False
    assert "no call template" in result["test_verification"]["reason"]


def test_js_helper_parses_literals_and_splits_arguments():
    assert js_synth._split_args("1, 'a,b', [2, 3]") == ["1", "'a,b'", "[2, 3]"]
    assert js_synth._parse_literal("30") == (True, 30)
    assert js_synth._parse_literal("'x'") == (True, "x")
    assert js_synth._parse_literal("[1, true]") == (True, [1, True])
    assert js_synth._parse_literal("someVar")[0] is False
