"""Repeatable benchmark harness against curated public repositories."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.errors import AnalysisError  # noqa: E402
from app.runner import analyze  # noqa: E402

DEFAULT_REPOS = ROOT / "benchmarks" / "repos.json"


def load_repos(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    repos = data.get("repos") if isinstance(data, dict) else data
    if not isinstance(repos, list):
        raise ValueError("repos.json must contain a 'repos' list")
    return repos


def run_benchmark(
    repos: list[dict[str, Any]],
    max_mutants: int,
    timeout: int,
    only: set[str] | None = None,
    synth: bool = False,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for entry in repos:
        name = str(entry.get("name", entry.get("url", "repo")))
        if only and name not in only and entry.get("url") not in only:
            continue
        url = entry.get("url")
        started = time.monotonic()
        record: dict[str, Any] = {
            "name": name,
            "url": url,
            "sample": bool(entry.get("sample", False)),
            "settings": {
                "max_mutants": max_mutants,
                "timeout": timeout,
                "synth": synth,
            },
        }
        try:
            result = analyze(
                url=None if entry.get("sample") else url,
                progress=lambda *args: None,
                max_mutants=max_mutants,
                timeout_per_mutant=timeout,
                sample=bool(entry.get("sample", False)),
                synth_enabled=synth,
            )
            record["status"] = "ok"
            record["duration_s"] = result["duration_s"]
            record["summary"] = result["summary"]
            record["runner"] = result["baseline"]["runner"]
        except AnalysisError as exc:
            record["status"] = "error"
            record["error"] = exc.message
            record["output_tail"] = exc.output[:500]
        except Exception as exc:  # noqa: BLE001
            record["status"] = "error"
            record["error"] = f"{type(exc).__name__}: {exc}"
        record["elapsed_s"] = round(time.monotonic() - started, 2)
        results.append(record)
        print(
            f"{name}: {record['status']} "
            f"({record.get('summary', {}).get('score', '-')}%) "
            f"in {record['elapsed_s']}s",
            flush=True,
        )
    return results


def render_summary(results: list[dict[str, Any]], settings: dict[str, Any]) -> str:
    lines = [
        "# Mutante benchmark results",
        "",
        f"- Date: {time.strftime('%Y-%m-%d')}",
        f"- Max mutants: {settings.get('max_mutants')}",
        f"- Timeout per mutant: {settings.get('timeout')}s",
        "",
        "| Repository | Status | Score | Killed | Survived | Total | Duration |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for record in results:
        summary = record.get("summary") or {}
        lines.append(
            f"| {record['name']} | {record['status']} "
            f"| {summary.get('score', '-')} | {summary.get('killed', '-')} "
            f"| {summary.get('survived', '-')} | {summary.get('total', '-')} "
            f"| {record['elapsed_s']}s |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repos", default=str(DEFAULT_REPOS))
    parser.add_argument("--only", default="")
    parser.add_argument("--max-mutants", type=int, default=10)
    parser.add_argument("--timeout", type=int, default=10)
    parser.add_argument("--output-dir", default="benchmarks/results")
    parser.add_argument("--no-synth", action="store_true")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args(argv)

    repos = load_repos(Path(args.repos))
    if args.offline:
        repos = [entry for entry in repos if entry.get("sample")]
    only = {item.strip() for item in args.only.split(",") if item.strip()} or None
    settings = {
        "max_mutants": args.max_mutants,
        "timeout": args.timeout,
        "synth": not args.no_synth,
    }
    results = run_benchmark(
        repos,
        max_mutants=args.max_mutants,
        timeout=args.timeout,
        only=only,
        synth=not args.no_synth,
    )
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    payload = {"settings": settings, "results": results}
    (out_dir / f"{stamp}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    summary = render_summary(results, settings)
    (out_dir / f"{stamp}.md").write_text(summary, encoding="utf-8")
    print(summary)
    return 0 if all(r["status"] == "ok" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
