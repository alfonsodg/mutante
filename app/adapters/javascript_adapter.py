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
    "not": "negation removal",
    "return": "return value removal",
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


def _find_candidates(path: Path, root: Path, source: str) -> list[dict[str, Any]]:
    rel = path.relative_to(root).as_posix()
    masked = mask_js(source)
    starts = _line_starts(source)
    lines = source.splitlines()
    candidates: list[dict[str, Any]] = []
    patterns: list[tuple[str, re.Pattern[str], str]] = [
        ("compare", re.compile(r"===|!==|==|!=|>=|<=|>|<"), "compare"),
        ("boolop", re.compile(r"&&|\|\|"), "boolop"),
        ("binop", re.compile(r" \+ | \- "), "binop"),
        ("constant", re.compile(r"\btrue\b|\bfalse\b"), "constant"),
        ("not", re.compile(r"!(?!=)"), "not"),
        ("return", re.compile(r"\breturn\s+[^;\n]+"), "return"),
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
    masked_lines = masked.splitlines()
    for lineno, _line in enumerate(lines, start=1):
        masked_line = masked_lines[lineno - 1] if lineno - 1 < len(masked_lines) else ""
        line_start = starts[lineno - 1]
        for _name, pattern, op_name in patterns:
            for match in pattern.finditer(masked_line):
                text = match.group(0)
                start = line_start + match.start()
                end = line_start + match.end()
                if op_name == "compare":
                    if text == ">" and match.start() > 0 and masked_line[match.start() - 1] == "=":
                        continue
                    replacement = swap_map[text]
                elif op_name == "boolop":
                    replacement = swap_map[text]
                elif op_name == "binop":
                    replacement = swap_map[text]
                elif op_name == "constant":
                    replacement = swap_map[text]
                elif op_name == "not":
                    replacement = ""
                    end = start + 1
                    while end < len(masked_line) and masked_line[end] == " ":
                        end += 1
                else:
                    replacement = "return undefined"
                if op_name == "return" and text.strip() == "return undefined":
                    continue
                mutated = source[:start] + replacement + source[end:]
                candidates.append(
                    {
                        "file": rel,
                        "line": lineno,
                        "col": match.start(),
                        "operator": op_name,
                        "operator_label": LABELS.get(op_name, op_name),
                        "before": text.strip(),
                        "after": replacement.strip() if op_name != "not" else "(removed !)",
                        "diff": mutator.make_diff(source, mutated, rel),
                        "func_name": None,
                        "func_args": [],
                        "extra": {
                            "from_op": text.strip(),
                            "to_op": replacement.strip(),
                        },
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
        if "jest" in deps and (repo / "node_modules").exists():
            return ["npx", "--no-install", "jest", "--runInBand"]
        if "vitest" in deps and (repo / "node_modules").exists():
            return ["npx", "--no-install", "vitest", "run"]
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
