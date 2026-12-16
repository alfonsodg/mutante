"""Shared mutation models, operator tables and source-offset helpers."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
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
    ast.In: ("in", ast.NotIn),
    ast.NotIn: ("not in", ast.In),
    ast.Is: ("is", ast.IsNot),
    ast.IsNot: ("is not", ast.Is),
}
COMPARE_TEXT = {
    ast.GtE: ">=",
    ast.Gt: ">",
    ast.LtE: "<=",
    ast.Lt: "<",
    ast.NotEq: "!=",
    ast.Eq: "==",
    ast.In: "in",
    ast.NotIn: "not in",
    ast.Is: "is",
    ast.IsNot: "is not",
}

BINOP_SWAPS: dict[type[ast.operator], tuple[str, str]] = {
    ast.Add: ("+", "-"),
    ast.Sub: ("-", "+"),
    ast.Mult: ("*", "/"),
    ast.Div: ("/", "*"),
}

CALL_SWAPS = {"min": "max", "max": "min", "any": "all", "all": "any"}

OPERATOR_LABELS = {
    "compare": "comparison boundary",
    "boolop": "boolean logic",
    "binop": "arithmetic",
    "augassign": "augmented assignment",
    "constant": "constant value",
    "string": "string literal",
    "not": "negation removal",
    "return": "return value removal",
    "condition": "condition negation",
    "ifexp": "conditional expression swap",
    "loop_control": "loop control",
    "except_swallow": "exception swallowing",
    "call_swap": "call swap",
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
    after = raw[node_start:start].decode("utf-8") + replacement + raw[end:node_end].decode("utf-8")
    return before, after
