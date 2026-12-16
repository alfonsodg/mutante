import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_benchmark():
    spec = importlib.util.spec_from_file_location(
        "benchmark_script", ROOT / "scripts" / "benchmark.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_benchmark_repos_catalog():
    benchmark = _load_benchmark()
    repos = benchmark.load_repos(ROOT / "benchmarks" / "repos.json")
    assert len(repos) >= 3
    assert any(entry.get("sample") for entry in repos)
    assert all("url" in entry and "name" in entry for entry in repos)


def test_benchmark_runs_offline_sample(tmp_path):
    benchmark = _load_benchmark()
    output_dir = tmp_path / "results"
    code = benchmark.main(
        [
            "--offline",
            "--max-mutants",
            "2",
            "--timeout",
            "5",
            "--no-synth",
            "--output-dir",
            str(output_dir),
        ]
    )
    assert code == 0
    json_files = list(output_dir.glob("*.json"))
    md_files = list(output_dir.glob("*.md"))
    assert len(json_files) == 1
    assert len(md_files) == 1
    payload = json.loads(json_files[0].read_text(encoding="utf-8"))
    assert payload["results"][0]["status"] == "ok"
    assert payload["results"][0]["summary"]["total"] == 2
    assert "mutante-demo" in md_files[0].read_text(encoding="utf-8")


def test_benchmark_records_errors(tmp_path):
    benchmark = _load_benchmark()
    results = benchmark.run_benchmark(
        [{"name": "bad", "url": "https://gitlab.com/not/allowed"}],
        max_mutants=1,
        timeout=2,
        synth=False,
    )
    assert results[0]["status"] == "error"
    assert results[0]["error"]
    summary = benchmark.render_summary(results, {"max_mutants": 1, "timeout": 2})
    assert "| bad | error |" in summary
