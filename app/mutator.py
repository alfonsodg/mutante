"""AST-based mutation engine.

Generates small, realistic source mutations (one edit per mutant) using the
standard library ``ast`` module and byte-precise source positions.
"""

from __future__ import annotations

import ast
import difflib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    "node_modules",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".eggs",
}
SKIP_FILES = {"setup.py", "conftest.py"}
MAX_FILE_BYTES = 200_000
MAX_FILES = 40

COMPARE_SWAPS: dict[type[ast.cmpop], tuple[str, type[ast.cmpop]]] = {
    ast.Gt: (">", ast.GtE),
    ast.GtE: (">=", ast.Gt),
    ast.Lt: ("<", ast.LtE),
    ast.LtE: ("<=", ast.Lt),
    ast.Eq: ("==", ast.NotEq),
    ast.NotEq: ("!=", ast.Eq),
}
COMPARE_TEXT = {
    ast.GtE: ">=",
    ast.Gt: ">",
    ast.LtE: "<=",
    ast.Lt: "<",
    ast.NotEq: "!=",
    ast.Eq: "==",
}

BINOP_SWAPS: dict[type[ast.operator], tuple[str, str]] = {
    ast.Add: ("+", "-"),
    ast.Sub: ("-", "+"),
}

OPERATOR_LABELS = {
    "compare": "comparison boundary",
    "boolop": "boolean logic",
    "binop": "arithmetic",
    "constant": "constant value",
    "not": "negation removal",
    "return": "return value removal",
}


@dataclass
class Candidate:
    file: str
    line: int
    col: int
    operator: str
    start: int
    end: int
    replacement: str
    before: str
    after: str
    func_name: str | None = None
    func_args: list[str] = field(default_factory=list)
    source: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def _line_starts(raw: bytes) -> list[int]:
    starts = [0]
    for line in raw.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    return starts


def _offset(starts: list[int], lineno: int, col: int) -> int:
    return starts[lineno - 1] + col


def _segment(raw: bytes, starts: list[int], node: ast.AST) -> str:
    start = _offset(starts, node.lineno, node.col_offset)
    end = _offset(starts, node.end_lineno, node.end_col_offset)
    return raw[start:end].decode("utf-8")


def _between(
    raw: bytes, starts: list[int], first: ast.AST, second: ast.AST
) -> tuple[int, int, str]:
    start = _offset(starts, first.end_lineno, first.end_col_offset)
    end = _offset(starts, second.lineno, second.col_offset)
    return start, end, raw[start:end].decode("utf-8")


def _replace_token(between: str, old: str, new: str) -> str:
    stripped = between.strip()
    if stripped != old:
        return between.replace(old, new, 1)
    lead = between[: len(between) - len(between.lstrip())]
    trail = between[len(between.rstrip()) :]
    return f"{lead}{new}{trail}"


def _whole_node(
    raw: bytes, starts: list[int], node: ast.AST, start: int, end: int, replacement: str
) -> tuple[str, str]:
    node_start = _offset(starts, node.lineno, node.col_offset)
    node_end = _offset(starts, node.end_lineno, node.end_col_offset)
    before = raw[node_start:node_end].decode("utf-8")
    after = (
        raw[node_start:start].decode("utf-8")
        + replacement
        + raw[end:node_end].decode("utf-8")
    )
    return before, after


def _collect_file(path: Path, root: Path, source: str) -> list[Candidate]:
    rel = path.relative_to(root).as_posix()
    try:
        tree = ast.parse(source, filename=rel)
    except SyntaxError:
        return []

    raw = source.encode("utf-8")
    starts = _line_starts(raw)
    candidates: list[Candidate] = []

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

    def visit(
        node: ast.AST, func: str | None = None, func_args: list[str] | None = None
    ) -> None:
        next_func = func
        next_args = func_args or []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            next_func = node.name
            next_args = [a.arg for a in node.args.args + node.args.kwonlyargs]

        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            op = node.ops[0]
            swap = COMPARE_SWAPS.get(type(op))
            if swap:
                old_text, new_cls = swap
                new_text = COMPARE_TEXT[new_cls]
                start, end, between = _between(
                    raw, starts, node.left, node.comparators[0]
                )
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

        elif isinstance(node, ast.Constant):
            value = node.value
            new_text: str | None = None
            if isinstance(value, bool):
                new_text = "False" if value else "True"
            elif isinstance(value, int):
                new_text = (
                    "1" if value == 0 else ("0" if value == 1 else str(value + 1))
                )
            elif isinstance(value, float):
                new_text = (
                    "1.0"
                    if value == 0.0
                    else ("0.0" if value == 1.0 else str(value + 1.0))
                )
            if (
                new_text is not None
                and isinstance(value, (bool, int, float))
                and next_func is not None
            ):
                start = _offset(starts, node.lineno, node.col_offset)
                end = _offset(starts, node.end_lineno, node.end_col_offset)
                add(
                    node,
                    "constant",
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
                )

        for child in ast.iter_child_nodes(node):
            visit(child, next_func, next_args)

    visit(tree)
    return candidates


def _is_test_file(path: Path, root: Path) -> bool:
    rel_parts = path.relative_to(root).parts
    if any(part in {"tests", "test"} for part in rel_parts[:-1]):
        return True
    name = path.name
    return (
        name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"
    )


def iter_python_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS or part.startswith(".") for part in rel.parts[:-1]):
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
    mutated = (
        raw[: candidate.start]
        + candidate.replacement.encode("utf-8")
        + raw[candidate.end :]
    )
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


def generate_mutants(root: Path, max_mutants: int = 20) -> list[dict[str, Any]]:
    """Return serializable mutant dicts with full mutated file content attached."""
    all_candidates: list[Candidate] = []
    for path in iter_python_files(root):
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        all_candidates.extend(_collect_file(path, root, source))

    selected = _select(all_candidates, max_mutants)
    mutants: list[dict[str, Any]] = []
    for index, candidate in enumerate(selected, start=1):
        mutated_source = apply_candidate(candidate.source, candidate)
        mutants.append(
            {
                "id": f"M{index}",
                "file": candidate.file,
                "line": candidate.line,
                "col": candidate.col,
                "operator": candidate.operator,
                "operator_label": OPERATOR_LABELS.get(
                    candidate.operator, candidate.operator
                ),
                "before": candidate.before,
                "after": candidate.after,
                "diff": make_diff(candidate.source, mutated_source, candidate.file),
                "func_name": candidate.func_name,
                "func_args": candidate.func_args,
                "extra": candidate.extra,
                "_mutated_source": mutated_source,
            }
        )
    return mutants
