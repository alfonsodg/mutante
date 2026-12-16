"""Repository ingestion, baseline execution and mutation runner."""

from __future__ import annotations

import shutil
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from . import cache, dependencies, diff_filter, enhance, flaky, history, llm, report, test_synth
from .adapters import get_adapter
from .adapters.base import LanguageAdapter
from .config import env_bool, env_int, env_str
from .coverage import collect_coverage
from .errors import AnalysisError, CancelledError
from .execution import run_mutant as _run_mutant
from .ingest import cleanup_stale_temp, clone_repo, run_baseline
from .sandbox import BaseSandbox, get_sandbox
from .security import (
    enforce_repo_limits,
    private_clone_token,
    validate_github_url,
)

SAMPLE_REPO = Path(__file__).resolve().parent.parent / "samples" / "mutante-demo"

ProgressFn = Callable[[str, str, int, int], None]


def detect_runner(repo: Path) -> str:
    adapter = get_adapter(repo)
    return adapter.display_name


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
                "timeout": 0,
                "error": 0,
                "score": 0,
            },
        )
        entry["generated"] += 1
        status = mutant["status"]
        if status in {"killed", "survived", "timeout", "error"}:
            entry[status] += 1
        else:
            entry["error"] += 1
    for entry in stats.values():
        valid = entry["generated"] - entry["error"]
        entry["score"] = round(entry["killed"] / valid * 100) if valid else 0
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
    changed_since: str | None = None,
    workers: int | None = None,
    locale: str | None = None,
    ref: str | None = None,
    install_deps: bool | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    max_mutants = max_mutants or env_int("MUTANTE_MAX_MUTANTS", 20, 1, 40)
    max_mutants = max(1, min(max_mutants, 40))
    timeout_per_mutant = timeout_per_mutant or env_int("MUTANTE_TIMEOUT", 10, 1, 60)
    baseline_timeout = env_int("MUTANTE_BASELINE_TIMEOUT", 30, 1, 300)
    workers = workers or env_int("MUTANTE_WORKERS", 2, 1, 8)
    workers = max(1, min(workers, 8))
    if use_coverage is None:
        use_coverage = env_bool("MUTANTE_USE_COVERAGE", False)
    if synth_enabled is None:
        synth_enabled = env_bool("MUTANTE_SYNTH_ENABLED", True)
    from . import i18n

    locale = i18n.normalize_locale(locale or env_str("MUTANTE_LOCALE", "en"))
    sandbox = get_sandbox(sandbox_backend)
    warnings: list[str] = []

    cleanup_stale_temp()
    temp_root = Path(tempfile.mkdtemp(prefix="mutante-job-"))
    scratch_root = temp_root / "mutants"
    scratch_root.mkdir(parents=True, exist_ok=True)
    try:
        if sample:
            repo_dir = temp_root / "sample-repo"
            shutil.copytree(SAMPLE_REPO, repo_dir)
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
            repo_dir = clone_repo(
                normalized,
                temp_root,
                cancel_event=cancel_event,
                token=private_clone_token(normalized),
                ref=ref,
            )
            progress("baseline", "Detecting runner and running baseline tests…", 0, 0)

        max_bytes = env_int("MUTANTE_MAX_REPO_MB", 50, 1, 500) * 1024 * 1024
        max_files = env_int("MUTANTE_MAX_REPO_FILES", 5000, 10, 100000)
        enforce_repo_limits(repo_dir, max_bytes, max_files)

        adapter = get_adapter(repo_dir)
        progress("dependencies", "Checking repository dependencies…", 0, 0)
        deps_meta = dependencies.install_dependencies(
            repo_dir,
            adapter,
            cancel_event=cancel_event,
            warnings=warnings,
            enabled=install_deps,
        )
        if deps_meta.get("installed"):
            progress(
                "dependencies",
                f"Installed dependencies with {deps_meta['manager']}.",
                0,
                0,
            )
        baseline = run_baseline(repo_dir, adapter, baseline_timeout, sandbox, cancel_event)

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

        changed_lines: dict[str, set[int]] | None = None
        if changed_since:
            progress("diffing", f"Computing changed lines since {changed_since}…", 0, 0)
            changed_lines = diff_filter.changed_lines_since(repo_dir, changed_since)

        progress("mutating", "Generating AST mutants…", 0, 0)
        raw_mutants = adapter.generate_mutants(
            repo_dir,
            max_mutants=max_mutants,
            operators=operators,
            covered_lines=covered_lines,
            stats=coverage_stats,
            changed_lines=changed_lines,
        )

        llm_used = False
        llm_stats: dict[str, Any] = {}
        client = llm_client
        if client is None and llm.llm_enabled():
            client = llm.LLMClient()
        if client is not None and getattr(client, "configured", True):
            budget = max(1, min(5, max_mutants // 4))
            try:
                existing = {m["diff"] for m in raw_mutants}
                llm_mutants = llm.generate_llm_mutants(
                    repo_dir,
                    budget,
                    client,
                    existing_diffs=existing,
                    stats=llm_stats,
                )
                if changed_lines is not None:
                    llm_mutants = [
                        m for m in llm_mutants if m["line"] in changed_lines.get(m["file"], set())
                    ]
                if llm_mutants:
                    combined = raw_mutants[: max(0, max_mutants - len(llm_mutants))] + llm_mutants
                    combined.sort(key=lambda m: (m["file"], m["line"], m["col"], m["operator"]))
                    for index, item in enumerate(combined, start=1):
                        item["id"] = f"M{index}"
                    raw_mutants = combined
                    llm_used = True
            except llm.LLMError as exc:
                warnings.append(f"LLM mutations skipped: {exc}")

        if not raw_mutants and not changed_since:
            raise AnalysisError("No mutable code was found for this repository and configuration.")
        total = len(raw_mutants)
        results_by_id: dict[str, dict[str, Any]] = {}
        cache_meta: dict[str, Any] = {"enabled": cache.cache_enabled(), "hits": 0}
        to_run = list(raw_mutants)
        mutation_cache = None
        if cache_meta["enabled"] and raw_mutants:
            mutation_cache = cache.MutationCache()
            fingerprint = cache.repo_fingerprint(repo_dir)
            if fingerprint:
                to_run = []
                for mutant in raw_mutants:
                    key = cache.mutant_key(fingerprint, adapter.name, timeout_per_mutant, mutant)
                    cached = mutation_cache.get(key)
                    if cached is not None:
                        results_by_id[mutant["id"]] = cached
                        cache_meta["hits"] += 1
                    else:
                        to_run.append((mutant, key))
        else:
            to_run = [(mutant, None) for mutant in raw_mutants]
        done = cache_meta["hits"]
        if total:
            suffix = f" ({cache_meta['hits']} cached)" if cache_meta["hits"] else ""
            progress("running", f"Running tests against {total} mutants{suffix}…", done, total)

        cancelled = False
        if to_run:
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
                    ): (mutant, key)
                    for mutant, key in to_run
                }
                for future in as_completed(futures):
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        break
                    mutant, key = futures[future]
                    try:
                        outcome = future.result()
                    except CancelledError:
                        cancelled = True
                        break
                    except Exception as exc:  # noqa: BLE001
                        outcome = {
                            "status": "error",
                            "reason": "runner_error",
                            "output_tail": f"Runner error: {exc}",
                        }
                    results_by_id[mutant["id"]] = outcome
                    if key is not None and mutation_cache is not None:
                        mutation_cache.put(key, outcome)
                    done += 1
                    progress("running", f"Tested {done}/{total} mutants…", done, total)
        if cancelled or (cancel_event is not None and cancel_event.is_set()):
            raise CancelledError()

        raw_by_id = {m["id"]: m for m in raw_mutants}
        enriched: list[dict[str, Any]] = []
        for mutant in raw_mutants:
            clean = {k: v for k, v in mutant.items() if not k.startswith("_")}
            clean = report.enrich_mutant(clean, locale=locale)
            clean.update(
                results_by_id.get(
                    mutant["id"],
                    {"status": "error", "reason": "missing", "output_tail": ""},
                )
            )
            enriched.append(clean)

        if client is not None and getattr(client, "configured", True):
            enhance.enhance_survivors(
                repo_dir,
                enriched,
                raw_by_id,
                client,
                adapter,
                sandbox,
                scratch_root,
                synth_enabled,
                warnings,
            )

        if synth_enabled and adapter.name in {"python", "javascript"}:
            survivors = [m for m in enriched if m["status"] == "survived"]
            synth_timeout = env_int("MUTANTE_SYNTH_TIMEOUT", 5, 1, 30)
            for clean in survivors:
                if clean.get("test_verified"):
                    continue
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
                        "reason": "test synthesis is not available for this repository language",
                    }

        killed = sum(1 for m in enriched if m["status"] == "killed")
        survived = sum(1 for m in enriched if m["status"] == "survived")
        timed_out = sum(1 for m in enriched if m["status"] == "timeout")
        errored = sum(1 for m in enriched if m["status"] == "error")
        valid = total - errored
        if total == 0 and changed_since:
            score = 100
            verdict = (
                "No se encontraron cambios mutables en el diff."
                if locale == "es"
                else "No mutable changes were found in the diff."
            )
        else:
            score = round((killed / valid) * 100) if valid else 0
            verdict = report.score_verdict(score, locale=locale)
        flaky_meta = flaky.check_flaky(
            repo_dir,
            adapter,
            sandbox,
            baseline_timeout,
            enriched,
            cancel_event,
            warnings,
        )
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
                sum(len(v) for v in covered_lines.values()) if covered_lines is not None else 0
            ),
            "total_candidates": coverage_stats.get("total_candidates", 0),
            "skipped_by_coverage": coverage_stats.get("skipped_by_coverage", 0),
            "warning": coverage_warning,
        }
        result = {
            "repo_url": display_url,
            "locale": locale,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "duration_s": round(time.monotonic() - started, 2),
            "baseline": baseline,
            "dependencies": deps_meta,
            "sandbox": sandbox.describe(),
            "warnings": warnings,
            "coverage": coverage_meta,
            "flaky": flaky_meta,
            "incremental": {
                "enabled": changed_lines is not None,
                "base_ref": changed_since,
                "changed_lines": (
                    sum(len(v) for v in changed_lines.values()) if changed_lines is not None else 0
                ),
                "skipped_by_diff": coverage_stats.get("skipped_by_diff", 0),
            },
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
                "llm_cache_hit": bool(llm_stats.get("cache_hit")),
                "mutation_cache": cache_meta,
                "install_deps": bool(deps_meta.get("enabled")),
                "synth_enabled": bool(synth_enabled),
                "locale": locale,
            },
            "summary": {
                "total": total,
                "killed": killed,
                "survived": survived,
                "timeout": timed_out,
                "error": errored,
                "valid": valid,
                "score": score,
                "verdict": verdict,
                "by_operator": _operator_stats(enriched),
            },
            "mutants": enriched,
            "killing_tests": killing_tests,
        }
        result["executive_summary"] = history.executive_summary(result, locale)
        result["markdown_report"] = report.render_markdown(result, locale=locale)
        if total:
            done_message = f"Done: {killed}/{valid} mutants killed ({score}% score)."
        elif changed_since:
            done_message = "Done: no mutable changes found in the diff."
        else:
            done_message = "Done: no mutants were generated."
        progress("done", done_message, total, total)
        return result
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)
