import shutil
from pathlib import Path

import pytest

from app import runner
from app.adapters import get_adapter
from app.adapters.javascript_adapter import JavaScriptAdapter, mask_js
from app.adapters.python_adapter import PythonAdapter
from app.errors import AnalysisError

ROOT = Path(__file__).resolve().parent.parent
PY_SAMPLE = ROOT / "samples" / "mutante-demo"
JS_SAMPLE = ROOT / "samples" / "mutante-demo-js"


def test_python_adapter_detection_and_mutants():
    adapter = get_adapter(PY_SAMPLE)
    assert isinstance(adapter, PythonAdapter)
    assert adapter.name == "python"
    assert "-m" in adapter.test_command(PY_SAMPLE)
    assert adapter.test_files(PY_SAMPLE)
    mutants = adapter.generate_mutants(PY_SAMPLE, max_mutants=5)
    assert len(mutants) == 5
    assert all(m["source"] == "ast" for m in mutants)


def test_js_adapter_detection_and_mutants():
    adapter = get_adapter(JS_SAMPLE)
    assert isinstance(adapter, JavaScriptAdapter)
    assert adapter.name == "javascript"
    assert adapter.test_command(JS_SAMPLE) == ["node", "--test"]
    mutants = adapter.generate_mutants(JS_SAMPLE, max_mutants=20)
    assert mutants
    assert {"compare", "boolop", "return"} <= {m["operator"] for m in mutants}
    assert all(m["file"] == "pricing.js" for m in mutants)
    assert all(m["diff"] for m in mutants)


def test_js_adapter_semantic_operators_and_function_context(tmp_path):
    (tmp_path / "package.json").write_text('{"type": "module"}', encoding="utf-8")
    (tmp_path / "mod.js").write_text(
        "export function f(x, flag) {\n"
        '  const label = flag ? "yes" : "no";\n'
        "  const total = Math.max(x, 10);\n"
        '  if (label === "yes" && x > 0) {\n'
        "    return total + 1;\n"
        "  }\n"
        "  return total;\n"
        "}\n",
        encoding="utf-8",
    )
    adapter = JavaScriptAdapter()
    mutants = adapter.generate_mutants(tmp_path, max_mutants=100)
    operators = {m["operator"] for m in mutants}
    assert {"string", "call_swap", "compare", "boolop", "binop", "constant"} <= operators
    assert any(m["before"] == "Math.max" and m["after"] == "Math.min" for m in mutants)
    assert any(m["operator"] == "string" and m["after"] == '""' for m in mutants)
    compare = next(
        m for m in mutants if m["operator"] == "compare" and m["extra"].get("left") == "x"
    )
    assert compare["func_name"] == "f"
    assert compare["func_args"] == ["x", "flag"]
    assert compare["extra"]["right"] == "0"


def test_js_adapter_uses_local_jest_and_vitest_binaries(tmp_path):
    (tmp_path / "package.json").write_text(
        '{"devDependencies": {"jest": "^29.0.0"}}', encoding="utf-8"
    )
    (tmp_path / "mod.test.js").write_text("test('x', () => {});\n", encoding="utf-8")
    adapter = JavaScriptAdapter()
    assert adapter.test_command(tmp_path) == ["node", "--test"]
    binary = tmp_path / "node_modules" / ".bin" / "jest"
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    assert adapter.test_command(tmp_path) == ["node_modules/.bin/jest", "--runInBand"]
    (tmp_path / "package.json").write_text(
        '{"devDependencies": {"vitest": "^2.0.0"}}', encoding="utf-8"
    )
    vitest = tmp_path / "node_modules" / ".bin" / "vitest"
    vitest.write_text("#!/bin/sh\n", encoding="utf-8")
    assert adapter.test_command(tmp_path) == ["node_modules/.bin/vitest", "run"]


def test_js_mask_hides_strings_and_comments():
    source = 'const a = "x > 1"; // a > 1\nconst b = 1 > 2;\n'
    masked = mask_js(source)
    assert masked.count(">") == 1
    assert len(masked) == len(source)


def test_unsupported_repo_raises(tmp_path):
    (tmp_path / "README.md").write_text("no code here", encoding="utf-8")
    with pytest.raises(AnalysisError):
        get_adapter(tmp_path)


def test_js_adapter_end_to_end():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    result = runner.analyze(
        url=None,
        local_path=JS_SAMPLE,
        progress=lambda *a: None,
        max_mutants=4,
        timeout_per_mutant=10,
        synth_enabled=False,
    )
    assert result["baseline"]["passed"] is True
    assert result["settings"]["language"] == "javascript"
    assert result["summary"]["total"] == 4
    assert result["summary"]["survived"] >= 1
    assert result["mutants"][0]["file"] == "pricing.js"


def test_python_adapter_ignores_virtualenv_and_tooling_dirs(tmp_path):
    (tmp_path / "app.py").write_text("def f(x):\n    return x > 0\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    real = tmp_path / "tests" / "test_app.py"
    real.write_text("from app import f\n\ndef test_ok():\n    assert f(1)\n", encoding="utf-8")
    for folder in (".venv", "venv", "node_modules", "worktrees", "build", ".hidden"):
        fake_dir = tmp_path / folder / "tests"
        fake_dir.mkdir(parents=True)
        (fake_dir / "test_fake.py").write_text(
            "def test_fake():\n    assert True\n", encoding="utf-8"
        )
    adapter = PythonAdapter()
    assert adapter.detect(tmp_path) is True
    assert adapter.test_files(tmp_path) == [real]
