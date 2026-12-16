"""Explanations, suggested tests and Markdown report rendering."""

from __future__ import annotations

import re
from typing import Any

BOUNDARY_HINTS = {
    (">", ">="): "where the two sides are equal (the boundary value itself)",
    (">=", ">"): "where the two sides are equal (the boundary value itself)",
    ("<", "<="): "where the two sides are equal (the boundary value itself)",
    ("<=", "<"): "where the two sides are equal (the boundary value itself)",
    ("==", "!="): "where the two sides are equal",
    ("!=", "=="): "where the two sides differ",
}


def explain(mutant: dict[str, Any]) -> tuple[str, str]:
    """Return (plain-language explanation, confidence)."""
    op = mutant["operator"]
    before = mutant["before"].strip()
    after = mutant["after"].strip()
    extra = mutant.get("extra") or {}
    where = f"{mutant['file']}:{mutant['line']}"

    if op == "compare":
        hint = BOUNDARY_HINTS.get(
            (extra.get("from_op"), extra.get("to_op")), "the boundary case"
        )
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
    elif op == "constant":
        text = (
            f"All tests still pass when `{before}` is replaced by `{after}` at {where}. "
            "The assertions do not depend on this value, or the case that distinguishes them is missing."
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
        hint = BOUNDARY_HINTS.get(
            (extra.get("from_op"), extra.get("to_op")), "the boundary input"
        )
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
            call_args = ", ".join(
                f"{a}={value if a == arg else '...'}" for a in func_args
            )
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
        body = (
            f"    result = {call}\n"
            f"    assert result == ...  # expected value under `{before}`"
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
            "# Assert the numeric result of this expression so +/- cannot be swapped."
        )
        body = (
            f"    result = {name}(...)  # TODO: inputs reaching line {line}\n"
            f"    assert result == ...  # TODO: expected value under `{before}`"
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


def enrich_mutant(mutant: dict[str, Any]) -> dict[str, Any]:
    explanation, confidence = explain(mutant)
    enriched = dict(mutant)
    enriched["explanation"] = explanation
    enriched["confidence"] = confidence
    enriched["possible_equivalent"] = False
    enriched["suggested_test"] = suggest_test(mutant)
    return enriched


def score_verdict(score: int) -> str:
    if score >= 80:
        return "Strong suite — most injected bugs were caught."
    if score >= 50:
        return "Needs attention — several injected bugs slipped through."
    return "Weak suite — your tests miss many realistic bugs."


def render_markdown(result: dict[str, Any]) -> str:
    summary = result["summary"]
    lines = [
        "# Mutante report",
        "",
        f"- **Repository**: {result['repo_url']}",
        f"- **Runner**: {result['baseline']['runner']}",
        f"- **Baseline**: {'passed' if result['baseline']['passed'] else 'failed'}",
        f"- **Mutation score**: **{summary['score']}%** ({summary['killed']} killed / {summary['total']} total)",
        f"- **Verdict**: {summary['verdict']}",
        "",
        "## Surviving mutants",
        "",
    ]
    survivors = [m for m in result["mutants"] if m["status"] == "survived"]
    if not survivors:
        lines.append("No surviving mutants — every injected bug was caught.")
    for mutant in survivors:
        lines.extend(
            [
                f"### {mutant['id']} · `{mutant['file']}:{mutant['line']}` · {mutant['operator_label']}",
                "",
                f"`{mutant['before'].strip()}` -> `{mutant['after'].strip()}`",
                "",
                mutant["explanation"],
                "",
                "```diff",
                mutant["diff"].rstrip(),
                "```",
                "",
                "**Suggested test**",
                "",
                "```python",
                mutant["suggested_test"].rstrip(),
                "```",
                "",
            ]
        )
    killed = [m for m in result["mutants"] if m["status"] != "survived"]
    if killed:
        lines.extend(["## Killed mutants", ""])
        for mutant in killed:
            lines.append(
                f"- {mutant['id']} `{mutant['file']}:{mutant['line']}` "
                f"`{mutant['before'].strip()}` -> `{mutant['after'].strip()}`"
            )
        lines.append("")
    return "\n".join(lines)
