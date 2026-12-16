"""Repository ingestion, baseline execution and mutation runner."""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from . import mutator, report

SAMPLE_REPO = Path(__file__).resolve().parent.parent / "samples" / "mutante-demo"
GITHUB_RE = re.compile(
    r"^https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$"
)
COPY_IGNORE = shutil.ignore_patterns(
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "env",
    "node_modules",
    ".tox",
)

ProgressFn = Callable[[str, str, int, int], None]


class AnalysisError(Exception):
    def __init__(self, message: str, output: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.output = output


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, default)))
    except ValueError:
        return default


def _tail(text: str, limit: int = 1200) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return "…" + text[-limit:]


def validate_github_url(url: str) -> str:
    url = (url or "").strip()
    match = GITHUB_RE.match(url)
    if not match:
        raise AnalysisError(
            "Only public GitHub repository URLs are supported, for example "
            "https://github.com/owner/repo"
        )
    owner, repo = match.group(1), match.group(2)
    return f"https://github.com/{owner}/{repo}.git"


def _run(
    cmd: list[str], cwd: Path, timeout: int, env: dict[str, str] | None = None
) -> tuple[int, str, bool]:
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
        start_new_session=True,
    )
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out or "", False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, _ = proc.communicate()
        return -9, out or "", True


def _test_env(repo: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("PYTEST_ADDOPTS", None)
    env["PYTHONPATH"] = str(repo)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def clone_repo(url: str, workdir: Path) -> Path:
    dest = workdir / "repo"
    cmd = ["git", "clone", "--depth", "1", "--single-branch", url, str(dest)]
    code, out, timed_out = _run(
        cmd, workdir, timeout=60, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    )
    if timed_out:
        raise AnalysisError("Cloning the repository timed out after 60s.", _tail(out))
    if code != 0 or not dest.is_dir():
        raise AnalysisError("Could not clone the repository. Is it public?", _tail(out))
    return dest


def detect_runner(repo: Path) -> str:
    has_tests = any(
        p.name.startswith("test_") or p.name.endswith("_test.py")
        for p in repo.rglob("*.py")
        if ".git" not in p.parts
    )
    if not has_tests:
        raise AnalysisError(
            "No pytest tests detected. Mutante needs at least one test_*.py file."
        )
    return "pytest"


def run_baseline(repo: Path, timeout: int) -> dict[str, Any]:
    started = time.monotonic()
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "--disable-warnings",
    ]
    code, out, timed_out = _run(cmd, repo, timeout, _test_env(repo))
    duration = round(time.monotonic() - started, 2)
    if timed_out:
        raise AnalysisError(
            f"Baseline tests timed out after {timeout}s. Mutante does not mutate a repo whose suite does not finish.",
            _tail(out),
        )
    if code == 5:
        raise AnalysisError("pytest collected no tests in this repository.", _tail(out))
    if code != 0:
        raise AnalysisError(
            "Baseline tests are failing. Mutante will not mutate a red suite — fix the tests first.",
            _tail(out),
        )
    return {
        "runner": "pytest",
        "passed": True,
        "duration_s": duration,
        "output_tail": _tail(out),
    }


def _run_mutant(
    source_repo: Path, mutant: dict[str, Any], timeout: int, scratch_root: Path
) -> dict[str, Any]:
    workdir = Path(tempfile.mkdtemp(prefix=f"{mutant['id']}-", dir=str(scratch_root)))
    copy = workdir / "repo"
    try:
        shutil.copytree(source_repo, copy, ignore=COPY_IGNORE)
        target = copy / mutant["file"]
        target.write_text(mutant["_mutated_source"], encoding="utf-8")
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--disable-warnings",
            "--maxfail=1",
        ]
        code, out, timed_out = _run(cmd, copy, timeout, _test_env(copy))
        if timed_out:
            return {
                "status": "killed",
                "reason": "timeout",
                "output_tail": f"Timed out after {timeout}s (counted as killed).",
            }
        if code == 0:
            return {
                "status": "survived",
                "reason": "tests_passed",
                "output_tail": _tail(out, 600),
            }
        return {
            "status": "killed",
            "reason": "tests_failed",
            "output_tail": _tail(out, 600),
        }
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def analyze(
    url: str | None,
    progress: ProgressFn,
    max_mutants: int | None = None,
    timeout_per_mutant: int | None = None,
    sample: bool = False,
) -> dict[str, Any]:
    started = time.monotonic()
    max_mutants = max_mutants or _env_int("MUTANTE_MAX_MUTANTS", 20)
    max_mutants = max(1, min(max_mutants, 40))
    timeout_per_mutant = timeout_per_mutant or _env_int("MUTANTE_TIMEOUT", 10)
    baseline_timeout = _env_int("MUTANTE_BASELINE_TIMEOUT", 30)
    workers = min(_env_int("MUTANTE_WORKERS", 2), 4)

    temp_root = Path(tempfile.mkdtemp(prefix="mutante-job-"))
    scratch_root = temp_root / "mutants"
    scratch_root.mkdir(parents=True, exist_ok=True)
    try:
        if sample:
            repo_dir = SAMPLE_REPO
            display_url = "bundled sample: mutante-demo"
            progress("baseline", "Running baseline tests on the sample repo…", 0, 0)
        else:
            normalized = validate_github_url(url or "")
            display_url = normalized.removesuffix(".git")
            progress("cloning", "Cloning repository (shallow clone)…", 0, 0)
            repo_dir = clone_repo(normalized, temp_root)
            progress("baseline", "Detecting runner and running baseline tests…", 0, 0)

        detect_runner(repo_dir)
        baseline = run_baseline(repo_dir, baseline_timeout)

        progress("mutating", "Generating AST mutants…", 0, 0)
        raw_mutants = mutator.generate_mutants(repo_dir, max_mutants=max_mutants)
        if not raw_mutants:
            raise AnalysisError("No mutable Python code was found in this repository.")
        total = len(raw_mutants)
        progress("running", f"Running tests against {total} mutants…", 0, total)

        done = 0
        results_by_id: dict[str, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(
                    _run_mutant, repo_dir, mutant, timeout_per_mutant, scratch_root
                ): mutant
                for mutant in raw_mutants
            }
            for future in as_completed(futures):
                mutant = futures[future]
                try:
                    outcome = future.result()
                except Exception as exc:  # noqa: BLE001
                    outcome = {
                        "status": "killed",
                        "reason": "runner_error",
                        "output_tail": f"Runner error: {exc}",
                    }
                results_by_id[mutant["id"]] = outcome
                done += 1
                progress("running", f"Tested {done}/{total} mutants…", done, total)

        enriched: list[dict[str, Any]] = []
        for mutant in raw_mutants:
            clean = {k: v for k, v in mutant.items() if not k.startswith("_")}
            clean = report.enrich_mutant(clean)
            clean.update(
                results_by_id.get(
                    mutant["id"],
                    {"status": "killed", "reason": "missing", "output_tail": ""},
                )
            )
            enriched.append(clean)

        killed = sum(1 for m in enriched if m["status"] == "killed")
        survived = total - killed
        score = round((killed / total) * 100) if total else 0
        result = {
            "repo_url": display_url,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "duration_s": round(time.monotonic() - started, 2),
            "baseline": baseline,
            "settings": {
                "max_mutants": max_mutants,
                "timeout_per_mutant_s": timeout_per_mutant,
                "workers": workers,
            },
            "summary": {
                "total": total,
                "killed": killed,
                "survived": survived,
                "score": score,
                "verdict": report.score_verdict(score),
            },
            "mutants": enriched,
        }
        result["markdown_report"] = report.render_markdown(result)
        progress(
            "done",
            f"Done: {killed}/{total} mutants killed ({score}% score).",
            total,
            total,
        )
        return result
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)
