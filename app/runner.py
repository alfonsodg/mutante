"""Repository ingestion, baseline execution and mutation runner."""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from . import llm, report, test_synth
from .adapters import get_adapter
from .adapters.base import LanguageAdapter
from .config import env_bool, env_int
from .coverage import collect_coverage
from .errors import AnalysisError, CancelledError
from .execution import run_mutant as _run_mutant
from .execution import tail as _tail
from .execution import test_env as _test_env
from .sandbox import BaseSandbox, LocalSandbox, get_sandbox
from .security import (
    enforce_repo_limits,
    validate_github_url,
)

SAMPLE_REPO = Path(__file__).resolve().parent.parent / "samples" / "mutante-demo"

ProgressFn = Callable[[str, str, int, int], None]


def clone_repo(
    url: str,
    workdir: Path,
    timeout: int = 60,
    cancel_event: threading.Event | None = None,
) -> Path:
    dest = workdir / "repo"
    cmd = [
        "git",
        "clone",
        "--depth",
        "1",
        "--single-branch",
        "--no-recurse-submodules",
        url,
        str(dest),
    ]
    safe_keys = {
        "PATH",
        "HOME",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "XDG_CONFIG_HOME",
    }
    env = {k: v for k, v in os.environ.items() if k in safe_keys}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    result = LocalSandbox().run(cmd, workdir, timeout, env, cancel_event)
    if result.cancelled:
        raise CancelledError()
    if result.timed_out:
        raise AnalysisError(
            f"Cloning the repository timed out after {timeout}s.", _tail(result.output)
        )
    if result.code != 0 or not dest.is_dir():
        raise AnalysisError(
            "Could not clone the repository. Is it public?", _tail(result.output)
        )
    return dest


def detect_runner(repo: Path) -> str:
    adapter = get_adapter(repo)
    return adapter.display_name


def run_baseline(
    repo: Path,
    adapter: LanguageAdapter,
    timeout: int,
    sandbox: BaseSandbox,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    cmd = adapter.test_command(repo)
    result = sandbox.run(cmd, repo, timeout, _test_env(repo), cancel_event)
    duration = round(time.monotonic() - started, 2)
    if result.cancelled:
        raise CancelledError()
    if result.timed_out:
        raise AnalysisError(
            f"Baseline tests timed out after {timeout}s. Mutante does not mutate a repo whose suite does not finish.",
            _tail(result.output),
        )
    if adapter.name == "python" and result.code == 5:
        raise AnalysisError(
            "pytest collected no tests in this repository.", _tail(result.output)
        )
    if result.code != 0:
        raise AnalysisError(
            "Baseline tests are failing. Mutante will not mutate a red suite — fix the tests first.",
            _tail(result.output),
        )
    return {
        "runner": adapter.display_name,
        "language": adapter.name,
        "passed": True,
        "duration_s": duration,
        "output_tail": _tail(result.output),
    }


def _collect_coverage(
    repo: Path,
    adapter: LanguageAdapter,
    sandbox: BaseSandbox,
    timeout: int,
    temp_root: Path,
    cancel_event: threading.Event | None,
) -> tuple[dict[str, set[int]] | None, str | None]:
    return collect_coverage(repo, adapter, sandbox, timeout, temp_root, cancel_event)


def _operator_stats(mutants: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    for mutant in mutants:
        key = mutant["operator"]
        entry = stats.setdefault(
            key,
            {
                "operator": key,
                "label": mutant.get("operator_label", key),
                "generated": 0,
                "killed": 0,
                "survived": 0,
                "score": 0,
            },
        )
        entry["generated"] += 1
        if mutant["status"] == "killed":
            entry["killed"] += 1
        else:
            entry["survived"] += 1
    for entry in stats.values():
        total = entry["generated"]
        entry["score"] = round(entry["killed"] / total * 100) if total else 0
    return stats


def analyze(
    url: str | None,
    progress: ProgressFn,
    max_mutants: int | None = None,
    timeout_per_mutant: int | None = None,
    sample: bool = False,
    local_path: str | Path | None = None,
    operators: set[str] | None = None,
    use_coverage: bool | None = None,
    cancel_event: threading.Event | None = None,
    llm_client: llm.LLMClient | None = None,
    synth_enabled: bool | None = None,
    sandbox_backend: str | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    max_mutants = max_mutants or env_int("MUTANTE_MAX_MUTANTS", 20, 1, 40)
    max_mutants = max(1, min(max_mutants, 40))
    timeout_per_mutant = timeout_per_mutant or env_int("MUTANTE_TIMEOUT", 10, 1, 60)
    baseline_timeout = env_int("MUTANTE_BASELINE_TIMEOUT", 30, 1, 300)
    workers = env_int("MUTANTE_WORKERS", 2, 1, 4)
    if use_coverage is None:
        use_coverage = env_bool("MUTANTE_USE_COVERAGE", False)
    if synth_enabled is None:
        synth_enabled = env_bool("MUTANTE_SYNTH_ENABLED", True)
    sandbox = get_sandbox(sandbox_backend)
    warnings: list[str] = []

    temp_root = Path(tempfile.mkdtemp(prefix="mutante-job-"))
    scratch_root = temp_root / "mutants"
    scratch_root.mkdir(parents=True, exist_ok=True)
    try:
        if sample:
            repo_dir = SAMPLE_REPO
            display_url = "bundled sample: mutante-demo"
            progress("baseline", "Running baseline tests on the sample repo…", 0, 0)
        elif local_path is not None:
            repo_dir = Path(local_path).resolve()
            if not repo_dir.is_dir():
                raise AnalysisError("Local path does not exist or is not a directory.")
            display_url = f"local: {repo_dir.name}"
            progress("baseline", "Detecting runner and running baseline tests…", 0, 0)
        else:
            normalized = validate_github_url(url or "")
            display_url = normalized.removesuffix(".git")
            progress("cloning", "Cloning repository (shallow clone)…", 0, 0)
            repo_dir = clone_repo(normalized, temp_root, cancel_event=cancel_event)
            progress("baseline", "Detecting runner and running baseline tests…", 0, 0)

        max_bytes = env_int("MUTANTE_MAX_REPO_MB", 50, 1, 500) * 1024 * 1024
        max_files = env_int("MUTANTE_MAX_REPO_FILES", 5000, 10, 100000)
        enforce_repo_limits(repo_dir, max_bytes, max_files)

        adapter = get_adapter(repo_dir)
        baseline = run_baseline(
            repo_dir, adapter, baseline_timeout, sandbox, cancel_event
        )

        covered_lines: dict[str, set[int]] | None = None
        coverage_warning: str | None = None
        coverage_stats: dict[str, int] = {}
        if use_coverage:
            progress("coverage", "Collecting line coverage…", 0, 0)
            covered_lines, coverage_warning = _collect_coverage(
                repo_dir, adapter, sandbox, baseline_timeout, temp_root, cancel_event
            )
            if coverage_warning:
                warnings.append(coverage_warning)

        progress("mutating", "Generating AST mutants…", 0, 0)
        raw_mutants = adapter.generate_mutants(
            repo_dir,
            max_mutants=max_mutants,
            operators=operators,
            covered_lines=covered_lines,
            stats=coverage_stats,
        )

        llm_used = False
        client = llm_client
        if client is None and llm.llm_enabled():
            client = llm.LLMClient()
        if client is not None and getattr(client, "configured", True):
            budget = max(1, min(5, max_mutants // 4))
            try:
                existing = {m["diff"] for m in raw_mutants}
                llm_mutants = llm.generate_llm_mutants(
                    repo_dir, budget, client, existing_diffs=existing
                )
                if llm_mutants:
                    combined = (
                        raw_mutants[: max(0, max_mutants - len(llm_mutants))]
                        + llm_mutants
                    )
                    combined.sort(
                        key=lambda m: (m["file"], m["line"], m["col"], m["operator"])
                    )
                    for index, item in enumerate(combined, start=1):
                        item["id"] = f"M{index}"
                    raw_mutants = combined
                    llm_used = True
            except llm.LLMError as exc:
                warnings.append(f"LLM mutations skipped: {exc}")

        if not raw_mutants:
            raise AnalysisError(
                "No mutable code was found for this repository and configuration."
            )
        total = len(raw_mutants)
        progress("running", f"Running tests against {total} mutants…", 0, total)

        done = 0
        results_by_id: dict[str, dict[str, Any]] = {}
        cancelled = False
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(
                    _run_mutant,
                    repo_dir,
                    mutant,
                    timeout_per_mutant,
                    scratch_root,
                    sandbox,
                    adapter,
                    cancel_event,
                ): mutant
                for mutant in raw_mutants
            }
            for future in as_completed(futures):
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                mutant = futures[future]
                try:
                    outcome = future.result()
                except CancelledError:
                    cancelled = True
                    break
                except Exception as exc:  # noqa: BLE001
                    outcome = {
                        "status": "killed",
                        "reason": "runner_error",
                        "output_tail": f"Runner error: {exc}",
                    }
                results_by_id[mutant["id"]] = outcome
                done += 1
                progress("running", f"Tested {done}/{total} mutants…", done, total)
        if cancelled or (cancel_event is not None and cancel_event.is_set()):
            raise CancelledError()

        raw_by_id = {m["id"]: m for m in raw_mutants}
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

        if client is not None and getattr(client, "configured", True):
            max_enhance = env_int("MUTANTE_LLM_MAX_SURVIVORS", 3, 0, 20)
            enhanced_count = 0
            for clean in enriched:
                if clean["status"] != "survived" or enhanced_count >= max_enhance:
                    continue
                try:
                    enhanced = llm.enhance_survivor(clean, client)
                    clean.update(enhanced)
                    enhanced_count += 1
                except llm.LLMError as exc:
                    warnings.append(f"LLM explanation skipped: {exc}")
                    break

        if synth_enabled and adapter.name == "python":
            survivors = [m for m in enriched if m["status"] == "survived"]
            synth_timeout = env_int("MUTANTE_SYNTH_TIMEOUT", 5, 1, 30)
            for clean in survivors:
                progress(
                    "synthesizing",
                    f"Verifying a killing test for {clean['id']}…",
                    done,
                    total,
                )
                try:
                    synthesis = test_synth.synthesize_test(
                        repo_dir,
                        raw_by_id[clean["id"]],
                        sandbox,
                        scratch_root,
                        timeout=synth_timeout,
                    )
                except Exception as exc:  # noqa: BLE001
                    synthesis = {
                        "test_verified": False,
                        "test_verification": {
                            "passed_on_original": False,
                            "failed_on_mutant": False,
                            "attempts": 0,
                            "reason": f"synthesis error: {type(exc).__name__}",
                        },
                    }
                clean["test_verified"] = bool(synthesis.get("test_verified"))
                clean["test_verification"] = synthesis.get("test_verification", {})
                if clean["test_verified"] and synthesis.get("suggested_test"):
                    clean["suggested_test"] = synthesis["suggested_test"]
        else:
            for clean in enriched:
                if clean["status"] == "survived":
                    clean["test_verified"] = False
                    clean["test_verification"] = {
                        "passed_on_original": False,
                        "failed_on_mutant": False,
                        "attempts": 0,
                        "reason": "test synthesis is currently available for Python repos only",
                    }

        killed = sum(1 for m in enriched if m["status"] == "killed")
        survived = total - killed
        score = round((killed / total) * 100) if total else 0
        verified_tests = [
            m["suggested_test"]
            for m in enriched
            if m["status"] == "survived" and m.get("test_verified")
        ]
        killing_tests = ""
        if verified_tests:
            parts = ["# Verified killing tests generated by Mutante\n"]
            for clean in enriched:
                if clean["status"] == "survived" and clean.get("test_verified"):
                    parts.append(
                        f"\n# {clean['id']} · {clean['file']}:{clean['line']} · "
                        f"{clean['before'].strip()} -> {clean['after'].strip()}\n"
                    )
                    parts.append(clean["suggested_test"].rstrip() + "\n")
            killing_tests = "".join(parts)

        coverage_meta: dict[str, Any] = {
            "enabled": bool(use_coverage),
            "available": covered_lines is not None,
            "covered_files": len(covered_lines) if covered_lines is not None else 0,
            "covered_lines": (
                sum(len(v) for v in covered_lines.values())
                if covered_lines is not None
                else 0
            ),
            "total_candidates": coverage_stats.get("total_candidates", 0),
            "skipped_by_coverage": coverage_stats.get("skipped_by_coverage", 0),
            "warning": coverage_warning,
        }
        result = {
            "repo_url": display_url,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "duration_s": round(time.monotonic() - started, 2),
            "baseline": baseline,
            "sandbox": sandbox.describe(),
            "warnings": warnings,
            "coverage": coverage_meta,
            "settings": {
                "max_mutants": max_mutants,
                "timeout_per_mutant_s": timeout_per_mutant,
                "baseline_timeout_s": baseline_timeout,
                "workers": workers,
                "language": adapter.name,
                "runner": adapter.display_name,
                "operators": sorted(operators) if operators else None,
                "use_coverage": bool(use_coverage),
                "llm_enabled": llm_used,
                "synth_enabled": bool(synth_enabled),
            },
            "summary": {
                "total": total,
                "killed": killed,
                "survived": survived,
                "score": score,
                "verdict": report.score_verdict(score),
                "by_operator": _operator_stats(enriched),
            },
            "mutants": enriched,
            "killing_tests": killing_tests,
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
