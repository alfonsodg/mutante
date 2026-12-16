"""Run comparison, trend history and executive summaries."""

from __future__ import annotations

from typing import Any

from . import i18n


def _survivor_key(mutant: dict[str, Any]) -> tuple[str, int, str, str]:
    return (
        str(mutant.get("file", "")),
        int(mutant.get("line", 0)),
        str(mutant.get("before", "")).strip(),
        str(mutant.get("after", "")).strip(),
    )


def summarize_result(result: dict[str, Any]) -> dict[str, Any]:
    summary = result.get("summary") or {}
    return {
        "score": summary.get("score", 0),
        "killed": summary.get("killed", 0),
        "survived": summary.get("survived", 0),
        "timeout": summary.get("timeout", 0),
        "error": summary.get("error", 0),
        "total": summary.get("total", 0),
        "valid": summary.get("valid", summary.get("total", 0)),
        "verdict": summary.get("verdict", ""),
    }


def build_comparison(
    current: dict[str, Any],
    previous: dict[str, Any],
    previous_job_id: str | None = None,
) -> dict[str, Any]:
    curr = summarize_result(current)
    prev = summarize_result(previous)
    prev_survivors = {
        _survivor_key(m) for m in previous.get("mutants", []) if m.get("status") == "survived"
    }
    curr_survivors = {
        _survivor_key(m) for m in current.get("mutants", []) if m.get("status") == "survived"
    }
    fixed = sorted(prev_survivors - curr_survivors)
    new = sorted(curr_survivors - prev_survivors)
    return {
        "previous_job_id": previous_job_id,
        "previous_score": prev["score"],
        "current_score": curr["score"],
        "delta": curr["score"] - prev["score"],
        "previous_survived": prev["survived"],
        "current_survived": curr["survived"],
        "fixed_survivors": [
            {"file": item[0], "line": item[1], "before": item[2], "after": item[3]}
            for item in fixed
        ],
        "new_survivors": [
            {"file": item[0], "line": item[1], "before": item[2], "after": item[3]} for item in new
        ],
    }


def executive_summary(result: dict[str, Any], locale: str | None = None) -> str:
    locale = i18n.normalize_locale(locale or result.get("locale") or "en")
    summary = result.get("summary") or {}
    score = summary.get("score", 0)
    killed = summary.get("killed", 0)
    survived = summary.get("survived", 0)
    valid = summary.get("valid", summary.get("total", 0))
    incremental = result.get("incremental") or {}
    if locale == "es":
        return i18n.executive_summary_es(
            int(summary.get("total", 0)),
            int(summary.get("killed", 0)),
            int(summary.get("valid", summary.get("total", 0))),
            int(summary.get("survived", 0)),
            int(summary.get("score", 0)),
            bool(incremental.get("enabled")),
            result.get("comparison"),
        )
    if summary.get("total", 0) == 0 and incremental.get("enabled"):
        return (
            "No mutable code changed in this diff, so there is nothing to "
            "mutate in incremental mode."
        )
    lines = [
        f"Mutante injected {summary.get('total', 0)} realistic bugs and the "
        f"test suite killed {killed} of {valid} valid mutants "
        f"(mutation score {score}%)."
    ]
    if survived:
        lines.append(
            f"{survived} mutant(s) survived, which means the tests still pass "
            "with those bugs in place. Start with the surviving mutants list "
            "and the verified killing tests."
        )
    else:
        lines.append("No mutant survived: the tests caught every injected bug in this run.")
    comparison = result.get("comparison")
    if comparison:
        delta = comparison.get("delta", 0)
        direction = "up" if delta > 0 else "down" if delta < 0 else "unchanged"
        lines.append(
            f"Compared with the previous run ({comparison.get('previous_score')}%), "
            f"the score is {direction} by {abs(delta)} points."
        )
    return " ".join(lines)


def history_entry(job: dict[str, Any]) -> dict[str, Any]:
    result = job.get("result") or {}
    entry = {
        "job_id": job.get("id"),
        "created_at": job.get("created_at"),
        "repo_url": result.get("repo_url"),
    }
    entry.update(summarize_result(result))
    entry["incremental"] = bool((result.get("incremental") or {}).get("enabled"))
    return entry


def list_history(store: Any, repo_url: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for job in store.list_completed_results(limit=200):
        entry = history_entry(job)
        if repo_url and entry.get("repo_url") != repo_url:
            continue
        entries.append(entry)
        if len(entries) >= limit:
            break
    return entries


def attach_history(result: dict[str, Any], store: Any, job_id: str) -> dict[str, Any]:
    repo_url = result.get("repo_url")
    previous = store.previous_completed_result(repo_url, exclude_job_id=job_id)
    if previous is not None:
        prev_job, prev_result = previous
        result["comparison"] = build_comparison(
            result, prev_result, previous_job_id=prev_job.get("id")
        )
    result["executive_summary"] = executive_summary(result, result.get("locale"))
    return result
