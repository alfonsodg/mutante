import json
from pathlib import Path

import pytest

from app import cli

SAMPLE = str(Path(__file__).resolve().parent.parent / "samples" / "mutante-demo")


def test_cli_help_exits_zero(capsys):
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["analyze", "--help"])
    assert excinfo.value.code == 0
    assert "analyze" in capsys.readouterr().out


def test_cli_local_json_output(tmp_path, capsys):
    out = tmp_path / "report.json"
    code = cli.main(
        [
            "analyze",
            SAMPLE,
            "--format",
            "json",
            "--output",
            str(out),
            "--no-synth",
            "--max-mutants",
            "3",
            "--operators",
            "compare",
            "--quiet",
        ]
    )
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["baseline"]["passed"] is True
    assert payload["summary"]["total"] >= 1
    assert "markdown_report" not in payload


def test_cli_json_output_alongside_markdown(tmp_path):
    md = tmp_path / "report.md"
    js = tmp_path / "result.json"
    code = cli.main(
        [
            "analyze",
            SAMPLE,
            "--format",
            "md",
            "--output",
            str(md),
            "--json-output",
            str(js),
            "--no-synth",
            "--max-mutants",
            "2",
            "--operators",
            "compare",
            "--quiet",
        ]
    )
    assert code == 0
    assert md.exists()
    payload = json.loads(js.read_text(encoding="utf-8"))
    assert payload["summary"]["total"] >= 1


def test_cli_markdown_and_text_formats(capsys):
    code = cli.main(
        [
            "analyze",
            SAMPLE,
            "--format",
            "md",
            "--no-synth",
            "--max-mutants",
            "2",
            "--operators",
            "compare",
            "--quiet",
        ]
    )
    assert code == 0
    assert "# Mutante report" in capsys.readouterr().out

    code = cli.main(
        [
            "analyze",
            SAMPLE,
            "--format",
            "text",
            "--no-synth",
            "--max-mutants",
            "2",
            "--operators",
            "compare",
            "--quiet",
        ]
    )
    assert code == 0
    assert "Mutation score:" in capsys.readouterr().out


def test_cli_score_gate_returns_two(tmp_path):
    out = tmp_path / "report.md"
    code = cli.main(
        [
            "analyze",
            SAMPLE,
            "--format",
            "md",
            "--output",
            str(out),
            "--no-synth",
            "--max-mutants",
            "3",
            "--operators",
            "compare",
            "--min-score",
            "101",
            "--quiet",
        ]
    )
    assert code == 2
    assert out.exists()


def test_cli_error_returns_one(tmp_path):
    code = cli.main(["analyze", str(tmp_path / "missing")])
    assert code == 1
