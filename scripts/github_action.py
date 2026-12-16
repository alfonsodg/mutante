"""GitHub Action entry point: run Mutante, write summary and outputs."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import github_integration  # noqa: E402
from app.cli import EXIT_ERROR, EXIT_GATE_FAILED, EXIT_OK, build_parser, run_analyze  # noqa: E402


def _set_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(f"{name}={value}\n")


def _pr_ref() -> str | None:
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    repository = os.environ.get("GITHUB_REPOSITORY")
    if not event_path or not repository:
        return None
    try:
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    number = (event.get("pull_request") or {}).get("number") or event.get("number")
    if not number:
        return None
    return f"{repository}#{number}"


def _incremental_ref(source: str) -> str | None:
    if os.environ.get("INPUT_INCREMENTAL", "true").lower() == "false":
        return None
    if source.startswith(("http://", "https://")):
        return None
    base = os.environ.get("GITHUB_BASE_REF", "").strip()
    if not base:
        return None
    repo_dir = source if Path(source).is_dir() else "."
    candidates = []
    base_sha = os.environ.get("GITHUB_BASE_SHA", "").strip()
    if base_sha:
        candidates.append(base_sha)
    candidates.extend([f"origin/{base}", base])
    for ref in candidates:
        probe = subprocess.run(
            ["git", "-C", repo_dir, "rev-parse", "--verify", f"{ref}^{{commit}}"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if probe.returncode == 0:
            return ref
    return None


def _post_comment(result: dict, token: str) -> None:
    ref = _pr_ref()
    if not ref or not token:
        print("warning: comment requested but no PR context or token", file=sys.stderr)
        return
    try:
        response = github_integration.post_pr_review(result, ref, dry_run=False, token=token)
        print(
            f"PR review posted: inline={response.get('inline_comments', 0)} "
            f"skipped_duplicates={response.get('skipped_duplicates', False)}"
        )
    except github_integration.GitHubError as exc:
        print(f"warning: could not post PR review: {exc.message}", file=sys.stderr)


def main() -> int:
    source = os.environ.get("INPUT_URL") or os.environ.get("INPUT_PATH") or ""
    if not source:
        print("error: provide input url or path", file=sys.stderr)
        return EXIT_ERROR
    report_format = os.environ.get("INPUT_FORMAT", "md")
    output_file = os.environ.get("INPUT_OUTPUT", "mutante-report.md")
    json_file = Path("mutante-report.json")
    argv = [
        "analyze",
        source,
        "--format",
        report_format,
        "--output",
        output_file,
        "--json-output",
        str(json_file),
    ]
    max_mutants = os.environ.get("INPUT_MAX_MUTANTS", "").strip()
    if max_mutants:
        argv.extend(["--max-mutants", max_mutants])
    timeout = os.environ.get("INPUT_TIMEOUT", "").strip()
    if timeout:
        argv.extend(["--timeout", timeout])
    min_score = os.environ.get("INPUT_MIN_SCORE", "").strip()
    if min_score:
        argv.extend(["--min-score", min_score])
    operators = os.environ.get("INPUT_OPERATORS", "").strip()
    if operators:
        argv.extend(["--operators", operators])
    if os.environ.get("INPUT_USE_COVERAGE", "").lower() == "true":
        argv.append("--use-coverage")
    sandbox = os.environ.get("INPUT_SANDBOX", "").strip()
    if sandbox:
        argv.extend(["--sandbox", sandbox])
    incremental_ref = _incremental_ref(source)
    if incremental_ref:
        argv.extend(["--changed-since", incremental_ref])

    args = build_parser().parse_args(argv)
    code = run_analyze(args)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    output_path = Path(output_file)
    if summary_path and output_path.exists():
        summary = output_path.read_text(encoding="utf-8")
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(summary + "\n")
    _set_output("exit_code", str(code))
    _set_output("report_path", output_file)
    if code in (EXIT_OK, EXIT_GATE_FAILED):
        try:
            payload = json.loads(json_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        score = payload.get("summary", {}).get("score")
        if score is not None:
            _set_output("score", str(score))
        if os.environ.get("INPUT_COMMENT", "").lower() == "true" and payload:
            _post_comment(payload, os.environ.get("GITHUB_TOKEN", ""))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
