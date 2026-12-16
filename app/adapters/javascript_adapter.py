"""JavaScript/TypeScript adapter with a dependency-free tokenizer mutator."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .. import mutator
from .base import LanguageAdapter

JS_EXTENSIONS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"}
SKIP_DIRS = {
    ".git",
    "node_modules",
    "dist",
    "build",
    "coverage",
    ".next",
    ".turbo",
    "__pycache__",
    "worktrees",
}
LABELS = {
    "compare": "comparison boundary",
    "boolop": "boolean logic",
    "binop": "arithmetic",
    "constant": "constant value",
    "string": "string literal",
    "not": "negation removal",
    "return": "return value removal",
    "call_swap": "call swap",
}
FUNC_DECL_RE = re.compile(
    r"(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(([^)]*)\)"
    r"|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\(([^)]*)\)\s*=>"
    r"|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?([A-Za-z_$][\w$]*)\s*=>"
)
IDENT_RE = re.compile(r"^[A-Za-z_$][\w$]*$")
STRING_RE = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')
NUMERIC_RE = re.compile(r"(?<![\w$.])\d+(?:\.\d+)?(?![\w.])")
MATH_SWAP = {
    "Math.max": "Math.min",
    "Math.min": "Math.max",
    "Math.floor": "Math.ceil",
    "Math.ceil": "Math.floor",
}


def mask_js(source: str) -> str:
    """Replace strings/comments with spaces while preserving offsets/newlines."""
    out = list(source)
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            j = source.find("\n", i)
            j = n if j == -1 else j
            for k in range(i, j):
                out[k] = " "
            i = j
        elif ch == "/" and nxt == "*":
            j = source.find("*/", i + 2)
            j = n if j == -1 else j + 2
            for k in range(i, j):
                if source[k] != "\n":
                    out[k] = " "
            i = j
        elif ch in {"'", '"', "`"}:
            quote = ch
            j = i + 1
            while j < n:
                if source[j] == "\\":
                    j += 2
                    continue
                if source[j] == quote:
                    j += 1
                    break
                j += 1
            for k in range(i, j):
                if source[k] != "\n":
                    out[k] = " "
            i = j
        else:
            i += 1
    return "".join(out)


def _line_starts(source: str) -> list[int]:
    starts = [0]
    for line in source.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    return starts


def _is_test_file(path: Path, root: Path) -> bool:
    rel = path.relative_to(root)
    parts = rel.parts
    if any(p in {"node_modules", "dist", "build", "coverage"} for p in parts):
        return True
    if "__tests__" in parts or "tests" in parts[:-1] or "test" in parts[:-1]:
        return True
    name = path.name.lower()
    return ".test." in name or ".spec." in name


def _iter_js_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        if path.suffix not in JS_EXTENSIONS:
            continue
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS or part.startswith(".") for part in rel.parts[:-1]):
            continue
        if _is_test_file(path, root):
            continue
        files.append(path)
        if len(files) >= 40:
            break
    return files


def _function_ranges(masked_lines: list[str]) -> list[tuple[int, int, str, list[str]]]:
    """Return (start_line, end_line, name, params) ranges for JS functions."""
    before: list[int] = []
    after: list[int] = []
    depth = 0
    for masked_line in masked_lines:
        before.append(depth)
        depth += masked_line.count("{") - masked_line.count("}")
        after.append(depth)
    ranges: list[tuple[int, int, str, list[str]]] = []
    for index, masked_line in enumerate(masked_lines):
        match = FUNC_DECL_RE.search(masked_line)
        if not match:
            continue
        groups = match.groups()
        name = groups[0] or groups[2] or groups[4]
        raw_params = groups[1] if groups[1] is not None else groups[3]
        if raw_params is None:
            raw_params = groups[5]
        if not name:
            continue
        start_depth = before[index]
        end = index
        if "{" in masked_line:
            for candidate in range(index, len(masked_lines)):
                if after[candidate] <= start_depth:
                    end = candidate
                    break
            else:
                end = len(masked_lines) - 1
        params: list[str] = []
        for raw in (raw_params or "").split(","):
            token = raw.strip().split("=")[0].strip()
            if token:
                params.append(token)
        if any(not IDENT_RE.match(param) for param in params):
            params = []
        ranges.append((index + 1, end + 1, name, params))
    return ranges


def _enclosing_function(
    ranges: list[tuple[int, int, str, list[str]]], lineno: int
) -> tuple[str | None, list[str]]:
    best: tuple[int, str, list[str]] | None = None
    for start, end, name, params in ranges:
        if start <= lineno <= end and (best is None or start > best[0]):
            best = (start, name, params)
    if best is None:
        return None, []
    return best[1], best[2]


def _compare_operands(line: str, start: int, end: int) -> tuple[str, str]:
    left_match = re.search(r"([A-Za-z_$][\w$.]*|-?\d+(?:\.\d+)?)\s*$", line[:start])
    right_match = re.match(
        r"""\s*(-?\d+(?:\.\d+)?|[A-Za-z_$][\w$.]*|"[^"]*"|'[^']*')""",
        line[end:],
    )
    return (
        left_match.group(1) if left_match else "",
        right_match.group(1) if right_match else "",
    )


def _numeric_replacement(text: str) -> str:
    if "." in text:
        value = float(text)
        return "1.0" if value == 0 else ("0.0" if value == 1 else str(value + 1.0))
    value = int(text)
    return "1" if value == 0 else ("0" if value == 1 else str(value + 1))


def _find_candidates(path: Path, root: Path, source: str) -> list[dict[str, Any]]:
    rel = path.relative_to(root).as_posix()
    masked = mask_js(source)
    starts = _line_starts(source)
    lines = source.splitlines()
    masked_lines = masked.splitlines()
    func_ranges = _function_ranges(masked_lines)
    candidates: list[dict[str, Any]] = []
    patterns: list[tuple[str, re.Pattern[str]]] = [
        ("call_swap", re.compile(r"\bMath\.(?:max|min|floor|ceil)\b")),
        ("compare", re.compile(r"===|!==|==|!=|>=|<=|>|<")),
        ("boolop", re.compile(r"&&|\|\|")),
        ("binop", re.compile(r" \+ | \- ")),
        ("constant", re.compile(r"\btrue\b|\bfalse\b|" + NUMERIC_RE.pattern)),
        ("not", re.compile(r"!(?!=)")),
        ("return", re.compile(r"\breturn\s+[^;\n]+")),
    ]
    swap_map = {
        "===": "!==",
        "!==": "===",
        "==": "!=",
        "!=": "==",
        ">=": ">",
        "<=": "<",
        ">": ">=",
        "<": "<=",
        "&&": "||",
        "||": "&&",
        " + ": " - ",
        " - ": " + ",
        "true": "false",
        "false": "true",
    }
    for lineno, line in enumerate(lines, start=1):
        masked_line = masked_lines[lineno - 1] if lineno - 1 < len(masked_lines) else ""
        line_start = starts[lineno - 1]
        func_name, func_args = _enclosing_function(func_ranges, lineno)
        matches: list[tuple[str, int, int, str, str, dict[str, Any]]] = []
        for op_name, pattern in patterns:
            for match in pattern.finditer(masked_line):
                text = match.group(0)
                if op_name == "compare":
                    if text == ">" and match.start() > 0 and masked_line[match.start() - 1] == "=":
                        continue
                    replacement = swap_map[text]
                elif op_name == "call_swap":
                    replacement = MATH_SWAP[text]
                elif op_name == "constant":
                    replacement = swap_map.get(text) or _numeric_replacement(text)
                elif op_name == "not":
                    replacement = ""
                elif op_name == "return":
                    replacement = "return undefined"
                else:
                    replacement = swap_map[text]
                if op_name == "return" and text.strip() == "return undefined":
                    continue
                extra: dict[str, Any] = {"from_op": text.strip(), "to_op": replacement.strip()}
                if op_name == "compare":
                    left, right = _compare_operands(line, match.start(), match.end())
                    extra["left"] = left
                    extra["right"] = right
                matches.append((op_name, match.start(), match.end(), text, replacement, extra))
        stripped = line.strip()
        skip_strings = (
            stripped.startswith(("//", "/*", "*"))
            or re.search(
                r"^(?:import\b|export\b.*\bfrom\b)|\bfrom\s+['\"]|\brequire\s*\(|\bimport\s*\(",
                stripped,
            )
            is not None
        )
        if not skip_strings:
            for match in STRING_RE.finditer(line):
                text = match.group(0)
                if masked_line[match.start() : match.end()].strip():
                    continue
                if len(text) <= 2 or len(text) > 120 or "\n" in text:
                    continue
                replacement = '""' if text.startswith('"') else "''"
                extra = {"from_op": text.strip(), "to_op": replacement}
                matches.append(("string", match.start(), match.end(), text, replacement, extra))
        for op_name, match_start, match_end, text, replacement, extra in matches:
            start = line_start + match_start
            end = line_start + match_end
            if op_name == "not":
                end = start + 1
                while end < line_start + len(line) and source[end] == " ":
                    end += 1
            mutated = source[:start] + replacement + source[end:]
            candidates.append(
                {
                    "file": rel,
                    "line": lineno,
                    "col": match_start,
                    "operator": op_name,
                    "operator_label": LABELS.get(op_name, op_name),
                    "before": text.strip(),
                    "after": replacement.strip() if op_name != "not" else "(removed !)",
                    "diff": mutator.make_diff(source, mutated, rel),
                    "func_name": func_name,
                    "func_args": func_args,
                    "extra": extra,
                    "source": "ast",
                    "rationale": "",
                    "_mutated_source": mutated,
                }
            )
    return candidates


class JavaScriptAdapter(LanguageAdapter):
    name = "javascript"
    display_name = "JavaScript/TypeScript"

    def test_files(self, repo: Path) -> list[Path]:
        files: list[Path] = []
        for path in sorted(repo.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            if path.suffix not in JS_EXTENSIONS:
                continue
            if "node_modules" in path.parts:
                continue
            name = path.name.lower()
            if ".test." in name or ".spec." in name or "__tests__" in path.parts:
                files.append(path)
        return files

    def detect(self, repo: Path) -> bool:
        if not (repo / "package.json").exists():
            return False
        return bool(self.test_files(repo))

    def _package(self, repo: Path) -> dict[str, Any]:
        try:
            return json.loads((repo / "package.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def test_command(self, repo: Path) -> list[str]:
        package = self._package(repo)
        deps = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
        if "jest" in deps and (repo / "node_modules" / ".bin" / "jest").exists():
            return ["node_modules/.bin/jest", "--runInBand"]
        if "vitest" in deps and (repo / "node_modules" / ".bin" / "vitest").exists():
            return ["node_modules/.bin/vitest", "run"]
        return ["node", "--test"]

    def generate_mutants(
        self,
        repo: Path,
        max_mutants: int = 20,
        operators: set[str] | None = None,
        covered_lines: dict[str, set[int]] | None = None,
        stats: dict[str, int] | None = None,
        changed_lines: dict[str, set[int]] | None = None,
    ) -> list[dict[str, Any]]:
        all_candidates: list[dict[str, Any]] = []
        total_before = 0
        skipped = 0
        skipped_diff = 0
        for path in _iter_js_files(repo):
            try:
                source = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            rel = path.relative_to(repo).as_posix()
            found = _find_candidates(path, repo, source)
            if operators is not None:
                found = [c for c in found if c["operator"] in operators]
            total_before += len(found)
            if changed_lines is not None:
                allowed_diff = changed_lines.get(rel, set())
                kept_diff = [c for c in found if c["line"] in allowed_diff]
                skipped_diff += len(found) - len(kept_diff)
                found = kept_diff
            if covered_lines is not None:
                allowed = covered_lines.get(rel, set())
                kept = [c for c in found if c["line"] in allowed]
                skipped += len(found) - len(kept)
                found = kept
            all_candidates.extend(found)
        if stats is not None:
            stats["total_candidates"] = total_before
            stats["skipped_by_coverage"] = skipped
            stats["skipped_by_diff"] = skipped_diff
        if len(all_candidates) > max_mutants:
            buckets: dict[str, list[dict[str, Any]]] = {}
            for candidate in all_candidates:
                buckets.setdefault(candidate["operator"], []).append(candidate)
            selected: list[dict[str, Any]] = []
            keys = sorted(buckets)
            while len(selected) < max_mutants:
                added = False
                for key in keys:
                    if buckets[key] and len(selected) < max_mutants:
                        selected.append(buckets[key].pop(0))
                        added = True
                if not added:
                    break
            all_candidates = selected
        all_candidates.sort(key=lambda c: (c["file"], c["line"], c["col"]))
        for index, candidate in enumerate(all_candidates, start=1):
            candidate["id"] = f"M{index}"
        return all_candidates
