"""AST-based mutation engine.

Generates small, realistic source mutations (one edit per mutant) using the
standard library ``ast`` module and byte-precise source positions.
"""

from __future__ import annotations

import ast
import difflib
from pathlib import Path
from typing import Any

from .mutator_model import (
    BINOP_SWAPS,
    CALL_SWAPS,
    COMPARE_SWAPS,
    COMPARE_TEXT,
    MAX_FILE_BYTES,
    MAX_FILES,
    OPERATOR_LABELS,
    SKIP_DIRS,
    SKIP_FILES,
    Candidate,
    _between,
    _line_starts,
    _offset,
    _replace_token,
    _segment,
    _whole_node,
)


def _docstring_nodes(tree: ast.Module) -> set[int]:
    """Return ids of string constant nodes used as docstrings."""
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(
            node,
            (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
        ):
            body = getattr(node, "body", [])
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                found.add(id(body[0].value))
    return found


def _collect_file(path: Path, root: Path, source: str) -> list[Candidate]:
    rel = path.relative_to(root).as_posix()
    try:
        tree = ast.parse(source, filename=rel)
    except SyntaxError:
        return []

    raw = source.encode("utf-8")
    starts = _line_starts(raw)
    candidates: list[Candidate] = []
    docstrings = _docstring_nodes(tree)

    def add(
        node: ast.AST,
        operator: str,
        start: int,
        end: int,
        replacement: str,
        func: str | None,
        func_args: list[str],
        **extra: Any,
    ) -> None:
        before, after = _whole_node(raw, starts, node, start, end, replacement)
        candidates.append(
            Candidate(
                file=rel,
                line=node.lineno,
                col=node.col_offset,
                operator=operator,
                start=start,
                end=end,
                replacement=replacement,
                before=before,
                after=after,
                func_name=func,
                func_args=list(func_args),
                source=source,
                extra=extra,
            )
        )

    def _returns_none_annotation(node: ast.AST) -> bool:
        annotation = getattr(node, "returns", None)
        if isinstance(annotation, ast.Constant) and annotation.value is None:
            return True
        return isinstance(annotation, ast.Name) and annotation.id == "None"

    def visit(
        node: ast.AST,
        func: str | None = None,
        func_args: list[str] | None = None,
        returns_none: bool = False,
    ) -> None:
        next_func = func
        next_args = func_args or []
        next_returns_none = returns_none
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            next_func = node.name
            next_args = [a.arg for a in node.args.args + node.args.kwonlyargs]
            next_returns_none = _returns_none_annotation(node)

        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            op = node.ops[0]
            swap = COMPARE_SWAPS.get(type(op))
            if swap:
                old_text, new_cls = swap
                new_text = COMPARE_TEXT[new_cls]
                start, end, between = _between(raw, starts, node.left, node.comparators[0])
                replacement = _replace_token(between, old_text, new_text)
                add(
                    node,
                    "compare",
                    start,
                    end,
                    replacement,
                    next_func,
                    next_args,
                    from_op=old_text,
                    to_op=new_text,
                    left=_segment(raw, starts, node.left),
                    right=_segment(raw, starts, node.comparators[0]),
                )

        elif isinstance(node, ast.BoolOp) and len(node.values) >= 2:
            old_text = "and" if isinstance(node.op, ast.And) else "or"
            new_text = "or" if old_text == "and" else "and"
            start, end, between = _between(raw, starts, node.values[0], node.values[1])
            replacement = _replace_token(between, old_text, new_text)
            add(
                node,
                "boolop",
                start,
                end,
                replacement,
                next_func,
                next_args,
                from_op=old_text,
                to_op=new_text,
            )

        elif isinstance(node, ast.BinOp):
            swap = BINOP_SWAPS.get(type(node.op))
            if swap:
                old_text, new_text = swap
                start, end, between = _between(raw, starts, node.left, node.right)
                replacement = _replace_token(between, old_text, new_text)
                add(
                    node,
                    "binop",
                    start,
                    end,
                    replacement,
                    next_func,
                    next_args,
                    from_op=old_text,
                    to_op=new_text,
                )

        elif isinstance(node, ast.AugAssign):
            swap = BINOP_SWAPS.get(type(node.op))
            if swap:
                old_base, new_base = swap
                old_text = old_base + "="
                new_text = new_base + "="
                start, end, between = _between(raw, starts, node.target, node.value)
                replacement = _replace_token(between, old_text, new_text)
                add(
                    node,
                    "augassign",
                    start,
                    end,
                    replacement,
                    next_func,
                    next_args,
                    from_op=old_text,
                    to_op=new_text,
                )

        elif isinstance(node, ast.IfExp):
            start = _offset(starts, node.lineno, node.col_offset)
            end = _offset(starts, node.end_lineno, node.end_col_offset)
            body_src = _segment(raw, starts, node.body)
            test_src = _segment(raw, starts, node.test)
            else_src = _segment(raw, starts, node.orelse)
            replacement = f"({else_src}) if {test_src} else ({body_src})"
            add(
                node,
                "ifexp",
                start,
                end,
                replacement,
                next_func,
                next_args,
                from_op="if/else branches",
                to_op="swapped branches",
            )

        elif isinstance(node, ast.Constant):
            value = node.value
            new_text: str | None = None
            operator = "constant"
            if isinstance(value, bool):
                new_text = "False" if value else "True"
            elif isinstance(value, int):
                new_text = "1" if value == 0 else ("0" if value == 1 else str(value + 1))
            elif isinstance(value, float):
                new_text = "1.0" if value == 0.0 else ("0.0" if value == 1.0 else str(value + 1.0))
            elif (
                isinstance(value, str)
                and value
                and len(value) <= 120
                and id(node) not in docstrings
            ):
                new_text = '""'
                operator = "string"
            if new_text is not None and next_func is not None:
                start = _offset(starts, node.lineno, node.col_offset)
                end = _offset(starts, node.end_lineno, node.end_col_offset)
                add(
                    node,
                    operator,
                    start,
                    end,
                    new_text,
                    next_func,
                    next_args,
                    from_op=repr(value),
                    to_op=new_text,
                )

        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            start = _offset(starts, node.lineno, node.col_offset)
            end = _offset(starts, node.end_lineno, node.end_col_offset)
            operand = _segment(raw, starts, node.operand)
            add(
                node,
                "not",
                start,
                end,
                operand,
                next_func,
                next_args,
                from_op="not",
                to_op="",
            )

        elif isinstance(node, ast.Return) and node.value is not None:
            if not (isinstance(node.value, ast.Constant) and node.value.value is None):
                start = _offset(starts, node.lineno, node.col_offset)
                end = _offset(starts, node.end_lineno, node.end_col_offset)
                add(
                    node,
                    "return",
                    start,
                    end,
                    "return None",
                    next_func,
                    next_args,
                    from_op="return value",
                    to_op="return None",
                    func_returns_none=next_returns_none,
                )

        elif isinstance(node, ast.If) and not isinstance(node.test, ast.UnaryOp):
            test = node.test
            start = _offset(starts, test.lineno, test.col_offset)
            end = _offset(starts, test.end_lineno, test.end_col_offset)
            test_source = _segment(raw, starts, test)
            add(
                test,
                "condition",
                start,
                end,
                f"not ({test_source})",
                next_func,
                next_args,
                from_op="condition",
                to_op="negated condition",
                always_true=isinstance(test, ast.Constant) and bool(test.value),
            )

        elif isinstance(node, (ast.Break, ast.Continue)):
            start = _offset(starts, node.lineno, node.col_offset)
            end = _offset(starts, node.end_lineno, node.end_col_offset)
            replacement = "continue" if isinstance(node, ast.Break) else "break"
            add(
                node,
                "loop_control",
                start,
                end,
                replacement,
                next_func,
                next_args,
                from_op=type(node).__name__.lower(),
                to_op=replacement,
            )

        elif isinstance(node, ast.ExceptHandler) and node.body:
            first, last = node.body[0], node.body[-1]
            if not (len(node.body) == 1 and isinstance(first, ast.Pass)):
                start = _offset(starts, first.lineno, first.col_offset)
                end = _offset(starts, last.end_lineno, last.end_col_offset)
                add(
                    node,
                    "except_swallow",
                    start,
                    end,
                    "pass",
                    next_func,
                    next_args,
                    from_op="exception handler body",
                    to_op="pass",
                )

        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            new_name = CALL_SWAPS.get(node.func.id)
            if new_name:
                start = _offset(starts, node.func.lineno, node.func.col_offset)
                end = _offset(starts, node.func.end_lineno, node.func.end_col_offset)
                add(
                    node,
                    "call_swap",
                    start,
                    end,
                    new_name,
                    next_func,
                    next_args,
                    from_op=node.func.id,
                    to_op=new_name,
                )

        for child in ast.iter_child_nodes(node):
            visit(child, next_func, next_args, next_returns_none)

    visit(tree)
    return candidates


def _is_test_file(path: Path, root: Path) -> bool:
    rel_parts = path.relative_to(root).parts
    if any(part in {"tests", "test"} for part in rel_parts[:-1]):
        return True
    name = path.name
    return name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"


def iter_python_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS or part.startswith(".") for part in rel.parts[:-1]):
            continue
        if path.is_symlink():
            continue
        if path.name in SKIP_FILES or _is_test_file(path, root):
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
        except OSError:
            continue
        files.append(path)
        if len(files) >= MAX_FILES:
            break
    return files


def _select(candidates: list[Candidate], max_mutants: int) -> list[Candidate]:
    if len(candidates) <= max_mutants:
        return candidates
    buckets: dict[str, list[Candidate]] = {}
    for candidate in candidates:
        buckets.setdefault(candidate.operator, []).append(candidate)
    selected: list[Candidate] = []
    keys = sorted(buckets)
    while len(selected) < max_mutants:
        added = False
        for key in keys:
            if buckets[key] and len(selected) < max_mutants:
                selected.append(buckets[key].pop(0))
                added = True
        if not added:
            break
    selected.sort(key=lambda c: (c.file, c.line, c.col, c.operator))
    return selected


def apply_candidate(source: str, candidate: Candidate) -> str:
    raw = source.encode("utf-8")
    mutated = raw[: candidate.start] + candidate.replacement.encode("utf-8") + raw[candidate.end :]
    return mutated.decode("utf-8")


def make_diff(original: str, mutated: str, filename: str) -> str:
    diff = "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            mutated.splitlines(keepends=True),
            fromfile=f"a/{filename}",
            tofile=f"b/{filename}",
            lineterm="",
        )
    ).rstrip()
    return diff + "\n" if diff else ""


def generate_mutants(
    root: Path,
    max_mutants: int = 20,
    operators: set[str] | None = None,
    covered_lines: dict[str, set[int]] | None = None,
    stats: dict[str, int] | None = None,
    changed_lines: dict[str, set[int]] | None = None,
) -> list[dict[str, Any]]:
    """Return serializable mutant dicts with full mutated file content attached."""
    all_candidates: list[Candidate] = []
    total_before_coverage = 0
    skipped_coverage = 0
    skipped_diff = 0
    for path in iter_python_files(root):
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        candidates = _collect_file(path, root, source)
        if operators is not None:
            candidates = [c for c in candidates if c.operator in operators]
        total_before_coverage += len(candidates)
        rel = path.relative_to(root).as_posix()
        if changed_lines is not None:
            allowed_diff = changed_lines.get(rel, set())
            kept_diff = [c for c in candidates if c.line in allowed_diff]
            skipped_diff += len(candidates) - len(kept_diff)
            candidates = kept_diff
        if covered_lines is not None:
            allowed_lines = covered_lines.get(rel, set())
            kept = [c for c in candidates if c.line in allowed_lines]
            skipped_coverage += len(candidates) - len(kept)
            candidates = kept
        all_candidates.extend(candidates)
    if stats is not None:
        stats["total_candidates"] = total_before_coverage
        stats["skipped_by_coverage"] = skipped_coverage
        stats["skipped_by_diff"] = skipped_diff

    valid: list[Candidate] = []
    for candidate in all_candidates:
        mutated_source = apply_candidate(candidate.source, candidate)
        try:
            ast.parse(mutated_source, filename=candidate.file)
        except SyntaxError:
            continue
        candidate.extra["_mutated_source"] = mutated_source
        valid.append(candidate)

    selected = _select(valid, max_mutants)
    mutants: list[dict[str, Any]] = []
    for index, candidate in enumerate(selected, start=1):
        mutated_source = str(candidate.extra.pop("_mutated_source"))
        mutants.append(
            {
                "id": f"M{index}",
                "file": candidate.file,
                "line": candidate.line,
                "col": candidate.col,
                "operator": candidate.operator,
                "operator_label": OPERATOR_LABELS.get(candidate.operator, candidate.operator),
                "before": candidate.before,
                "after": candidate.after,
                "diff": make_diff(candidate.source, mutated_source, candidate.file),
                "func_name": candidate.func_name,
                "func_args": candidate.func_args,
                "extra": candidate.extra,
                "source": "ast",
                "rationale": "",
                "_mutated_source": mutated_source,
            }
        )
    return mutants
