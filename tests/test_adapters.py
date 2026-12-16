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
