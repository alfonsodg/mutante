"""Command-line interface for Mutante."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import report
from .errors import AnalysisError
from .runner import analyze

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_GATE_FAILED = 2


def _progress(stage: str, message: str, done: int, total: int) -> None:
    if os.environ.get("MUTANTE_QUIET") == "1":
        return
    counter = f" [{done}/{total}]" if total else ""
    print(f"[{stage}]{counter} {message}", file=sys.stderr, flush=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mutante",
        description="Find the bugs your test suite misses.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    analyze_parser = sub.add_parser("analyze", help="Run mutation testing")
    analyze_parser.add_argument(
        "source",
        help="Public GitHub repository URL or local repository path",
    )
    analyze_parser.add_argument("--max-mutants", type=int, default=None)
    analyze_parser.add_argument("--timeout", type=int, default=None)
    analyze_parser.add_argument("--format", choices=["md", "json", "text"], default="md")
    analyze_parser.add_argument("--output", "-o", default=None)
    analyze_parser.add_argument(
        "--json-output",
        default=None,
        help="Also write the machine-readable JSON result to this path",
    )
    analyze_parser.add_argument("--min-score", type=int, default=None)
    analyze_parser.add_argument(
        "--operators",
        default=None,
        help="Comma-separated operator allowlist (e.g. compare,binop)",
    )
    analyze_parser.add_argument("--use-coverage", action="store_true")
    analyze_parser.add_argument(
        "--locale",
        choices=["en", "es"],
        default=None,
        help="Report language (en or es)",
    )
    analyze_parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Parallel mutant workers (1-8)",
    )
    analyze_parser.add_argument(
        "--changed-since",
        default=None,
        help="Only mutate lines changed relative to this git ref",
    )
    analyze_parser.add_argument("--no-synth", action="store_true")
    analyze_parser.add_argument("--no-install-deps", action="store_true")
    analyze_parser.add_argument("--sandbox", choices=["local", "docker"], default=None)
    analyze_parser.add_argument("--quiet", action="store_true")
    return parser


def _render_text(result: dict[str, Any]) -> str:
    summary = result["summary"]
    lines = [
        f"Repository: {result['repo_url']}",
        f"Runner: {result['baseline']['runner']}",
        f"Mutation score: {summary['score']}% "
        f"({summary['killed']} killed / {summary['total']} total)",
        f"Verdict: {summary['verdict']}",
        "",
    ]
    survivors = [m for m in result["mutants"] if m["status"] == "survived"]
    if not survivors:
        lines.append("No surviving mutants.")
    for mutant in survivors:
        lines.append(
            f"{mutant['id']} {mutant['file']}:{mutant['line']} "
            f"{mutant['before'].strip()} -> {mutant['after'].strip()}"
        )
        lines.append(f"  {mutant['explanation']}")
        if mutant.get("test_verified"):
            lines.append("  killing test: verified")
    return "\n".join(lines) + "\n"


def _serializable(result: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in result.items() if k != "markdown_report"}


def run_analyze(args: argparse.Namespace) -> int:
    if args.quiet:
        os.environ["MUTANTE_QUIET"] = "1"
    source = args.source.strip()
    is_url = source.startswith(("http://", "https://"))
    operators = None
    if args.operators:
        operators = {item.strip() for item in args.operators.split(",") if item.strip()}
    try:
        result = analyze(
            url=source if is_url else None,
            local_path=None if is_url else Path(source),
            progress=_progress,
            max_mutants=args.max_mutants,
            timeout_per_mutant=args.timeout,
            operators=operators,
            use_coverage=True if args.use_coverage else None,
            synth_enabled=False if args.no_synth else None,
            sandbox_backend=args.sandbox,
            changed_since=args.changed_since,
            workers=args.workers,
            locale=args.locale,
            install_deps=False if args.no_install_deps else None,
        )
    except AnalysisError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        if exc.output:
            print(exc.output, file=sys.stderr)
        return EXIT_ERROR
    except Exception as exc:  # noqa: BLE001
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR

    if args.format == "json":
        output = json.dumps(_serializable(result), indent=2) + "\n"
    elif args.format == "text":
        output = _render_text(result)
    else:
        output = result.get("markdown_report") or report.render_markdown(result)
    if args.output:
        Path(args.output).write_text(output, encoding="utf-8")
    else:
        print(output, end="" if output.endswith("\n") else "\n")
    if args.json_output:
        serialized = json.dumps(_serializable(result), indent=2) + "\n"
        Path(args.json_output).write_text(serialized, encoding="utf-8")

    score = int(result["summary"]["score"])
    if args.min_score is not None and score < args.min_score:
        print(
            f"Score {score}% is below the required gate of {args.min_score}%.",
            file=sys.stderr,
        )
        return EXIT_GATE_FAILED
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "analyze":
        return run_analyze(args)
    parser.print_help()
    return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
