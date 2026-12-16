"""Explanations, suggested tests and Markdown report rendering."""

from __future__ import annotations

import re
from typing import Any

from . import i18n

BOUNDARY_HINTS = {
    (">", ">="): "where the two sides are equal (the boundary value itself)",
    (">=", ">"): "where the two sides are equal (the boundary value itself)",
    ("<", "<="): "where the two sides are equal (the boundary value itself)",
    ("<=", "<"): "where the two sides are equal (the boundary value itself)",
    ("==", "!="): "where the two sides are equal",
    ("!=", "=="): "where the two sides differ",
    ("in", "not in"): "where the item is a member of the collection",
    ("not in", "in"): "where the item is absent from the collection",
    ("is", "is not"): "where both sides are the same object",
    ("is not", "is"): "where both sides are distinct objects",
}

OPERATOR_HINTS = {
    "boolop": "where the two conditions disagree",
    "binop": "where the arithmetic result is asserted",
    "augassign": "where the accumulated value is asserted",
    "constant": "where the result depends on this constant",
    "string": "where the result or branch depends on this text",
    "not": "where the condition is false",
    "return": "where the caller asserts the returned value",
    "condition": "where the condition is false",
    "ifexp": "where the conditional expression result is asserted",
    "loop_control": "where the loop control changes behavior",
    "except_swallow": "where the exception handler has an observable effect",
    "call_swap": "where the swapped builtin changes the result",
}


def _equivalent_reason(mutant: dict[str, Any]) -> str | None:
    op = mutant.get("operator")
    extra = mutant.get("extra") or {}
    if op == "return" and extra.get("func_returns_none"):
        return "function is annotated to return None"
    if op == "condition" and extra.get("always_true"):
        return "condition is always true"
    if op == "loop_control" and extra.get("single_iteration"):
        return "loop runs at most once"
    if op == "constant" and extra.get("unused_local"):
        return "constant appears to be unused"
    return None


def explain(mutant: dict[str, Any], locale: str = "en") -> tuple[str, str]:
    """Return (plain-language explanation, confidence)."""
    op = mutant["operator"]
    before = mutant["before"].strip()
    after = mutant["after"].strip()
    extra = mutant.get("extra") or {}
    where = f"{mutant['file']}:{mutant['line']}"

    if i18n.normalize_locale(locale) == "es":
        localized = i18n.explanation_es(op, before, after, where, extra)
        if localized is not None:
            confidence = "medium" if op in {"constant", "return", "llm", "string"} else "high"
            return localized, confidence
    if op == "compare":
        hint = BOUNDARY_HINTS.get((extra.get("from_op"), extra.get("to_op")), "the boundary case")
        text = (
            f"All tests still pass when `{before}` becomes `{after}` at {where}. "
            f"No test checks {hint}, so this off-by-one bug would ship unnoticed."
        )
        confidence = "high"
    elif op == "boolop":
        text = (
            f"All tests still pass when `{before}` becomes `{after}` at {where}. "
            "No test exercises a case where the two conditions disagree."
        )
        confidence = "high"
    elif op == "binop":
        text = (
            f"All tests still pass when `{before}` is changed to `{after}` at {where}. "
            "The arithmetic result on this path is never asserted."
        )
        confidence = "high"
    elif op == "augassign":
        text = (
            f"All tests still pass when `{before}` becomes `{after}` at {where}. "
            "The accumulated value is never asserted on this path."
        )
        confidence = "high"
    elif op == "ifexp":
        text = (
            f"All tests still pass when the conditional expression branches are swapped "
            f"at {where}. No test distinguishes the true and false branches."
        )
        confidence = "high"
    elif op == "constant":
        text = (
            f"All tests still pass when `{before}` is replaced by `{after}` at {where}. "
            "The assertions do not depend on this value, or the case that distinguishes them is missing."
        )
        confidence = "medium"
    elif op == "string":
        text = (
            f"All tests still pass when the string literal `{before}` becomes `{after}` "
            f"at {where}. No assertion or branch depends on this text."
        )
        confidence = "medium"
    elif op == "not":
        text = (
            f"All tests still pass when the negation is removed (`{before}` -> `{after}`) at {where}. "
            "The false branch is never asserted."
        )
        confidence = "high"
    elif op == "return":
        text = (
            f"All tests still pass when `{before}` is replaced by `{after}` at {where}. "
            "The caller does not assert the returned value on this path."
        )
        confidence = "medium"
    elif op == "condition":
        text = (
            f"All tests still pass when the branch condition is negated (`{before}` -> `{after}`) "
            f"at {where}. Both branches need assertions to catch this."
        )
        confidence = "high"
    elif op == "loop_control":
        text = (
            f"All tests still pass when `{before}` becomes `{after}` at {where}. "
            "No test observes the loop stopping or continuing differently."
        )
        confidence = "high"
    elif op == "except_swallow":
        text = (
            f"All tests still pass when the exception handler body becomes `pass` at {where}. "
            "No test triggers this exception path and asserts the recovery behavior."
        )
        confidence = "high"
    elif op == "call_swap":
        text = (
            f"All tests still pass when `{before}` is replaced by `{after}` at {where}. "
            "No test covers inputs where the swapped call produces a different result."
        )
        confidence = "high"
    elif op == "llm":
        rationale = str(mutant.get("rationale") or "").strip()
        text = (
            rationale
            or f"All tests still pass with the LLM-proposed change `{before}` -> `{after}` at {where}."
        )
        confidence = "medium"
    else:
        text = f"Tests still pass with the mutation `{before}` -> `{after}` at {where}."
        confidence = "medium"
    return text, confidence


def suggest_test(mutant: dict[str, Any]) -> str:
    func = mutant.get("func_name")
    extra = mutant.get("extra") or {}
    op = mutant["operator"]
    line = mutant["line"]
    before = mutant["before"].strip()
    after = mutant["after"].strip()
    name = func or "target"
    test_name = f"test_kills_{name}_line_{line}"

    if op == "compare":
        hint = BOUNDARY_HINTS.get((extra.get("from_op"), extra.get("to_op")), "the boundary input")
        left = str(extra.get("left") or "").strip()
        right = str(extra.get("right") or "").strip()
        func_args = mutant.get("func_args") or []
        number = re.compile(r"^-?\d+(?:\.\d+)?$")
        boundary: tuple[str, str] | None = None
        if left in func_args and number.match(right):
            boundary = (left, right)
        elif right in func_args and number.match(left):
            boundary = (right, left)
        if boundary:
            arg, value = boundary
            call_args = ", ".join(f"{a}={value if a == arg else '...'}" for a in func_args)
            call = f"{name}({call_args})"
            comment = (
                f"# Mutant at line {line}: `{before}` -> `{after}`.\n"
                f"# Boundary case: {arg} = {value} makes the original and the mutant disagree."
            )
        else:
            call = f"{name}(...)"
            comment = (
                f"# Mutant at line {line}: `{before}` -> `{after}`.\n"
                f"# Pick inputs {hint} and assert the ORIGINAL behaviour."
            )
        body = f"    result = {call}\n    assert result == ...  # expected value under `{before}`"
    elif op == "condition":
        comment = (
            f"# Mutant at line {line}: `{before}` -> `{after}`.\n"
            "# Exercise both the true and false branch and assert each outcome."
        )
        body = (
            f"    result = {name}(...)  # TODO: input making the condition false\n"
            f"    assert result == ...  # expected value under `{before}`"
        )
    elif op == "except_swallow":
        comment = (
            f"# Mutant at line {line}: handler body replaced by `pass`.\n"
            "# Trigger the exception and assert the recovery result or side effect."
        )
        body = (
            f"    result = {name}(...)  # TODO: input that raises the handled exception\n"
            f"    assert result == ...  # expected recovery behavior"
        )
    elif op == "loop_control":
        comment = (
            f"# Mutant at line {line}: `{before}` -> `{after}`.\n"
            "# Assert how many iterations / which items the loop processes."
        )
        body = (
            f"    result = {name}(...)  # TODO: input with multiple loop iterations\n"
            f"    assert result == ...  # expected result under `{before}`"
        )
    elif op == "call_swap":
        comment = (
            f"# Mutant at line {line}: `{before}` -> `{after}`.\n"
            "# Assert a case where the original call and the swapped call disagree."
        )
        body = (
            f"    result = {name}(...)  # TODO: inputs separating {before} from {after}\n"
            f"    assert result == ...  # expected value under `{before}`"
        )
    elif op == "llm":
        rationale = str(mutant.get("rationale") or "").strip()
        comment = (
            f"# LLM-proposed mutant at line {line}: `{before}` -> `{after}`.\n"
            + (f"# Rationale: {rationale}\n" if rationale else "")
            + "# Assert the original behavior on an input affected by this change."
        )
        body = (
            f"    result = {name}(...)  # TODO: input affected by the change\n"
            f"    assert result == ...  # expected value under the original code"
        )
    elif op == "boolop":
        comment = (
            f"# Mutant at line {line}: `{before}` -> `{after}`.\n"
            "# Use two conditions that disagree (one true, one false) and assert the original outcome."
        )
        body = (
            f"    result = {name}(...)  # TODO: inputs where only one side is true\n"
            f"    assert result == ...  # TODO: expected value under `{before}`"
        )
    elif op == "binop":
        comment = (
            f"# Mutant at line {line}: `{before}` -> `{after}`.\n"
            "# Assert the numeric result of this expression so the operator swap cannot pass."
        )
        body = (
            f"    result = {name}(...)  # TODO: inputs reaching line {line}\n"
            f"    assert result == ...  # TODO: expected value under `{before}`"
        )
    elif op == "augassign":
        comment = (
            f"# Mutant at line {line}: `{before}` -> `{after}`.\n"
            "# Assert the accumulated value after this assignment."
        )
        body = (
            f"    result = {name}(...)  # TODO: inputs reaching line {line}\n"
            f"    assert result == ...  # TODO: expected value under `{before}`"
        )
    elif op == "ifexp":
        comment = (
            f"# Mutant at line {line}: branches of the conditional expression swapped.\n"
            "# Exercise both branches and assert each returned value."
        )
        body = (
            f"    result = {name}(...)  # TODO: input for each branch\n"
            f"    assert result == ...  # expected value under `{before}`"
        )
    elif op == "string":
        comment = (
            f"# Mutant at line {line}: `{before}` -> `{after}`.\n"
            "# Assert the text or branch that depends on this literal."
        )
        body = (
            f"    result = {name}(...)  # TODO: inputs reaching line {line}\n"
            f"    assert result == ...  # expected value under `{before}`"
        )
    elif op == "constant":
        comment = (
            f"# Mutant at line {line}: `{before}` -> `{after}`.\n"
            "# Assert a result that changes when this constant changes."
        )
        body = (
            f"    result = {name}(...)  # TODO: inputs reaching line {line}\n"
            f"    assert result == ...  # TODO: expected value under `{before}`"
        )
    elif op == "not":
        comment = (
            f"# Mutant at line {line}: `{before}` -> `{after}`.\n"
            "# Cover the case where the condition is false and assert the branch it takes."
        )
        body = (
            f"    result = {name}(...)  # TODO: input making the condition false\n"
            f"    assert result == ...  # TODO: expected value under `{before}`"
        )
    else:
        comment = (
            f"# Mutant at line {line}: `{before}` -> `{after}`.\n"
            "# Assert the return value on this path."
        )
        body = (
            f"    result = {name}(...)  # TODO: inputs reaching line {line}\n"
            f"    assert result is not None  # TODO: assert the exact expected value"
        )

    return f"def {test_name}():\n{comment}\n{body}\n"


def enrich_mutant(mutant: dict[str, Any], locale: str = "en") -> dict[str, Any]:
    explanation, confidence = explain(mutant, locale=locale)
    equivalent_reason = _equivalent_reason(mutant)
    enriched = dict(mutant)
    enriched["explanation"] = explanation
    enriched["confidence"] = confidence
    enriched["possible_equivalent"] = equivalent_reason is not None
    enriched["equivalent_reason"] = equivalent_reason or ""
    enriched["suggested_test"] = suggest_test(mutant)
    enriched.setdefault("source", "ast")
    enriched.setdefault("rationale", "")
    return enriched


def score_verdict(score: int, locale: str = "en") -> str:
    if score >= 80:
        verdict = "Strong suite — most injected bugs were caught."
    elif score >= 50:
        verdict = "Needs attention — several injected bugs slipped through."
    else:
        verdict = "Weak suite — your tests miss many realistic bugs."
    return i18n.localize_verdict(verdict, score, locale)


def render_markdown(result: dict[str, Any], locale: str | None = None) -> str:
    locale = i18n.normalize_locale(locale or result.get("locale") or "en")
    summary = result["summary"]
    sandbox = result.get("sandbox") or {}
    coverage = result.get("coverage") or {}
    lines = [
        i18n.t(locale, "report_title", "# Mutante report"),
        "",
    ]
    executive = result.get("executive_summary")
    if executive:
        lines.extend(
            [i18n.t(locale, "executive_summary", "## Executive summary"), "", executive, ""]
        )
    comparison = result.get("comparison")
    if comparison:
        delta = comparison.get("delta", 0)
        sign = "+" if delta > 0 else ""
        lines.extend(
            [
                i18n.t(locale, "comparison", "## Comparison with previous run"),
                "",
                f"- {i18n.t(locale, 'previous_job', 'Previous job')}: `{comparison.get('previous_job_id')}` "
                f"({comparison.get('previous_score')}%)",
                f"- {i18n.t(locale, 'current_score', 'Current score')}: {comparison.get('current_score')}% ({sign}{delta} {i18n.t(locale, 'points', 'points')})",
                f"- {i18n.t(locale, 'fixed_survivors', 'Fixed survivors')}: {len(comparison.get('fixed_survivors') or [])}",
                f"- {i18n.t(locale, 'new_survivors', 'New survivors')}: {len(comparison.get('new_survivors') or [])}",
                "",
            ]
        )
        for item in comparison.get("new_survivors") or []:
            lines.append(
                f"- {i18n.t(locale, 'new_survivor', 'New survivor')} `{item['file']}:{item['line']}` "
                f"`{item['before']}` -> `{item['after']}`"
            )
        if comparison.get("new_survivors"):
            lines.append("")
    lines.extend(
        [
            f"- **{i18n.t(locale, 'repository', 'Repository')}**: {result['repo_url']}",
            f"- **{i18n.t(locale, 'runner', 'Runner')}**: {result['baseline']['runner']}",
            f"- **{i18n.t(locale, 'baseline', 'Baseline')}**: {i18n.t(locale, 'passed' if result['baseline']['passed'] else 'failed', 'passed' if result['baseline']['passed'] else 'failed')}",
            f"- **{i18n.t(locale, 'sandbox', 'Sandbox')}**: {sandbox.get('backend', 'local')} ({i18n.t(locale, 'network', 'network')}: {sandbox.get('network', 'host')})",
            f"- **{i18n.t(locale, 'mutation_score', 'Mutation score')}**: **{summary['score']}%** ({summary['killed']} {i18n.t(locale, 'killed', 'killed')} / {summary['total']} total)",
            f"- **{i18n.t(locale, 'outcomes', 'Outcomes')}**: {summary.get('killed', 0)} {i18n.t(locale, 'killed', 'killed')} · {summary.get('survived', 0)} {i18n.t(locale, 'survived', 'survived')} · {summary.get('timeout', 0)} timeout · {summary.get('error', 0)} error",
            f"- **{i18n.t(locale, 'verdict', 'Verdict')}**: {summary['verdict']}",
            f"- {i18n.t(locale, 'score_rule', 'Score = killed / (total - errors); timeouts are valid but not killed.')}",
        ]
    )
    incremental = result.get("incremental") or {}
    if incremental.get("enabled"):
        lines.append(
            f"- **{i18n.t(locale, 'incremental', 'Incremental')}**: changed lines since {incremental.get('base_ref')} "
            f"({incremental.get('changed_lines', 0)} lines, "
            f"{incremental.get('skipped_by_diff', 0)} candidates skipped)"
        )
    if coverage.get("enabled"):
        lines.append(
            f"- **{i18n.t(locale, 'coverage', 'Coverage-guided')}**: {coverage.get('covered_lines', 0)} covered lines, "
            f"{coverage.get('skipped_by_coverage', 0)} candidates skipped"
        )
    for warning in result.get("warnings") or []:
        lines.append(f"- **{i18n.t(locale, 'warning', 'Warning')}**: {warning}")
    lines.extend(["", i18n.t(locale, "score_by_operator", "## Score by operator"), ""])
    by_operator = summary.get("by_operator") or {}
    if by_operator:
        lines.append(
            f"| {i18n.t(locale, 'operator', 'Operator')} | {i18n.t(locale, 'generated', 'Generated')} | "
            f"{i18n.t(locale, 'killed', 'Killed')} | {i18n.t(locale, 'survived', 'Survived')} | "
            f"{i18n.t(locale, 'score', 'Score')} |"
        )
        lines.append("| --- | --- | --- | --- | --- |")
        for key in sorted(by_operator):
            entry = by_operator[key]
            lines.append(
                f"| {entry['label']} | {entry['generated']} | {entry['killed']} "
                f"| {entry['survived']} | {entry['score']}% |"
            )
    else:
        lines.append(i18n.t(locale, "no_operator_stats", "No operator statistics available."))
    lines.extend(["", i18n.t(locale, "surviving_mutants", "## Surviving mutants"), ""])
    survivors = [m for m in result["mutants"] if m["status"] == "survived"]
    if not survivors:
        lines.append(
            i18n.t(locale, "no_survivors", "No surviving mutants — every injected bug was caught.")
        )
    for mutant in survivors:
        source = mutant.get("source", "ast")
        verified = mutant.get("test_verified")
        badge = f" · {i18n.t(locale, 'verified', 'verified')}" if verified else ""
        lines.extend(
            [
                f"### {mutant['id']} · `{mutant['file']}:{mutant['line']}` · {mutant['operator_label']} ({source}){badge}",
                "",
                f"`{mutant['before'].strip()}` -> `{mutant['after'].strip()}`",
                "",
                mutant["explanation"],
                "",
            ]
        )
        if mutant.get("possible_equivalent"):
            lines.extend(
                [
                    f"> {i18n.t(locale, 'possible_equivalent', 'Possible equivalent mutant')}: {mutant.get('equivalent_reason', '')}",
                    "",
                ]
            )
        lines.extend(
            [
                "```diff",
                mutant["diff"].rstrip(),
                "```",
                "",
                f"**{i18n.t(locale, 'suggested_test', 'Suggested test')}**"
                + (f" ({i18n.t(locale, 'verified', 'verified')})" if verified else ""),
                "",
                "```python",
                mutant["suggested_test"].rstrip(),
                "```",
                "",
            ]
        )
        verification = mutant.get("test_verification") or {}
        if verification and not verified:
            reason = verification.get("reason")
            if reason:
                lines.extend([f"_{i18n.t(locale, 'verification', 'Verification')}: {reason}_", ""])
    for status, key, title in (
        ("killed", "killed_mutants", "Killed mutants"),
        ("timeout", "timeout_mutants", "Timeout mutants"),
        ("error", "error_mutants", "Error mutants"),
    ):
        group = [m for m in result["mutants"] if m["status"] == status]
        if not group:
            continue
        lines.extend([i18n.t(locale, key, f"## {title}"), ""])
        for mutant in group:
            suffix = ""
            if status != "killed":
                suffix = f" ({mutant.get('reason', status)})"
            lines.append(
                f"- {mutant['id']} `{mutant['file']}:{mutant['line']}` "
                f"`{mutant['before'].strip()}` -> `{mutant['after'].strip()}`{suffix}"
            )
        lines.append("")
    return "\n".join(lines)
