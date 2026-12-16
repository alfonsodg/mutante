"""Deterministic killing-test synthesis and verification for JavaScript."""

from __future__ import annotations

import ast
import json
import math
import os
import posixpath
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from .execution import link_dependencies
from .sandbox import BaseSandbox

JS_SUFFIXES = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"}
COPY_IGNORE = shutil.ignore_patterns(
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "env",
    "node_modules",
    ".mutante-deps",
    ".tox",
)
NUMBER_RE = re.compile(r"^-?\d+(?:\.\d+)?$")


def _fallback(reason: str) -> dict[str, Any]:
    return {
        "test_verified": False,
        "test_verification": {
            "passed_on_original": False,
            "failed_on_mutant": False,
            "attempts": 0,
            "reason": reason,
        },
    }


def _node_env() -> dict[str, str]:
    keep = {"PATH", "HOME", "LANG", "LC_ALL", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"}
    env = {k: v for k, v in os.environ.items() if k in keep}
    env["NO_COLOR"] = "1"
    return env


def _split_args(text: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    quote = ""
    escape = False
    for char in text:
        if quote:
            current.append(char)
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == quote:
                quote = ""
            continue
        if char in {'"', "'", "`"}:
            quote = char
            current.append(char)
        elif char in "([{":
            depth += 1
            current.append(char)
        elif char in ")]}":
            depth -= 1
            current.append(char)
        elif char == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    tail = "".join(current).strip()
    if tail or parts:
        parts.append(tail)
    return parts


def _parse_literal(text: str) -> tuple[bool, Any]:
    raw = (text or "").strip()
    if not raw:
        return False, None
    if raw == "true":
        return True, True
    if raw == "false":
        return True, False
    if raw in {"null", "undefined"}:
        return True, None
    if NUMBER_RE.match(raw):
        return True, float(raw) if "." in raw else int(raw)
    if raw[0] in {'"', "'"} and raw[-1] == raw[0]:
        try:
            value = ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            return False, None
        if isinstance(value, str):
            return True, value
    if raw.startswith("[") and raw.endswith("]"):
        values: list[Any] = []
        inner = raw[1:-1].strip()
        if not inner:
            return True, values
        for part in _split_args(inner):
            ok, item = _parse_literal(part)
            if not ok:
                return False, None
            values.append(item)
        return True, values
    return False, None


def _js_literal(value: Any) -> str | None:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value) if math.isfinite(value) else None
    if isinstance(value, (str, list, dict)):
        return json.dumps(value)
    return None


def _is_test_path(path: Path, root: Path) -> bool:
    rel = path.relative_to(root)
    if any(part in {"node_modules", "dist", "build", "coverage"} for part in rel.parts):
        return False
    if any(part in {"__tests__", "tests", "test"} for part in rel.parts[:-1]):
        return True
    name = path.name.lower()
    return ".test." in name or ".spec." in name


def _test_files(repo: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(repo.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        if path.suffix not in JS_SUFFIXES:
            continue
        if _is_test_path(path, repo):
            files.append(path)
    return files


def _find_call_template(repo: Path, func_name: str, func_args: list[str]) -> dict[str, str] | None:
    pattern = re.compile(rf"\b{re.escape(func_name)}\s*\(([^()]*)\)")
    for test_file in _test_files(repo):
        try:
            source = test_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for match in pattern.finditer(source):
            raw_args = _split_args(match.group(1))
            if len(raw_args) != len(func_args):
                continue
            values: dict[str, str] = {}
            for arg, raw in zip(func_args, raw_args, strict=True):
                ok, _value = _parse_literal(raw)
                if not ok:
                    values = {}
                    break
                values[arg] = raw
            if values:
                return values
    return None


def _boundary_value(mutant: dict[str, Any], func_args: list[str]) -> tuple[str, Any] | None:
    if mutant.get("operator") != "compare":
        return None
    extra = mutant.get("extra") or {}
    left = str(extra.get("left", "")).strip()
    right = str(extra.get("right", "")).strip()
    if left in func_args:
        ok, value = _parse_literal(right)
        if ok and value is not None:
            return left, value
    if right in func_args:
        ok, value = _parse_literal(left)
        if ok and value is not None:
            return right, value
    return None


def _module_kind(repo: Path, rel_file: str, source: str) -> tuple[str, str]:
    package: dict[str, Any] = {}
    try:
        package = json.loads((repo / "package.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        package = {}
    is_esm = (
        package.get("type") == "module"
        or Path(rel_file).suffix == ".mjs"
        or bool(re.search(r"^\s*(?:export|import)\b", source, re.MULTILINE))
    )
    if is_esm:
        extension = ".test.js" if package.get("type") == "module" else ".test.mjs"
        return "esm", extension
    return "cjs", ".test.cjs"


def _import_line(kind: str, func_name: str, rel_file: str, test_dir_rel: str) -> str:
    target = posixpath.relpath(rel_file, test_dir_rel or ".")
    if not target.startswith("."):
        target = f"./{target}"
    if kind == "esm":
        return f'import {{ {func_name} }} from "{target}";'
    return f'const {{ {func_name} }} = require("{target}");'


def _probe_original(
    repo: Path,
    rel_file: str,
    func_name: str,
    values: list[Any],
    kind: str,
    sandbox: BaseSandbox,
    timeout: int,
) -> tuple[bool, Any]:
    args = ", ".join(_js_literal(value) or "null" for value in values)
    target = "./" + rel_file
    if kind == "esm":
        code = (
            f'import {{ {func_name} }} from "{target}";\n'
            f"const r = {func_name}({args});\n"
            "console.log(JSON.stringify({has: r !== undefined, value: r}));\n"
        )
        cmd = ["node", "--input-type=module", "-e", code]
    else:
        code = (
            f'const {{ {func_name} }} = require("{target}");\n'
            f"const r = {func_name}({args});\n"
            "console.log(JSON.stringify({has: r !== undefined, value: r}));\n"
        )
        cmd = ["node", "-e", code]
    result = sandbox.run(cmd, repo, timeout, _node_env())
    if result.timed_out or result.code != 0:
        return False, None
    for line in reversed((result.output or "").strip().splitlines()):
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("has"):
            return True, data.get("value")
        return True, _UNDEFINED
    return False, None


_UNDEFINED = object()


def _copy_repo(repo: Path, scratch_root: Path) -> Path:
    workdir = Path(tempfile.mkdtemp(prefix="synth-js-", dir=str(scratch_root)))
    dest = workdir / "repo"
    shutil.copytree(repo, dest, ignore=COPY_IGNORE)
    link_dependencies(repo, dest)
    return dest


def _run_single_test(
    repo_copy: Path, test_rel: str, sandbox: BaseSandbox, timeout: int
) -> tuple[int, bool, str]:
    result = sandbox.run(["node", "--test", test_rel], repo_copy, timeout, _node_env())
    return result.code, result.timed_out, result.output


def _test_dir_rel(repo: Path) -> str:
    for candidate in _test_files(repo):
        rel = candidate.parent.relative_to(repo).as_posix()
        return "" if rel == "." else rel
    return ""


def _build_test(
    kind: str,
    func_name: str,
    rel_file: str,
    test_dir_rel: str,
    mutant: dict[str, Any],
    values: list[Any],
    expected: Any,
) -> str | None:
    expected_js = "undefined" if expected is _UNDEFINED else _js_literal(expected)
    if expected_js is None:
        return None
    args = ", ".join(_js_literal(value) or "null" for value in values)
    if kind == "cjs":
        header = [
            'const test = require("node:test");',
            'const assert = require("node:assert/strict");',
        ]
    else:
        header = [
            'import test from "node:test";',
            'import assert from "node:assert/strict";',
        ]
    lines = [
        *header,
        _import_line(kind, func_name, rel_file, test_dir_rel),
        "",
        f'test("kills {func_name} line {mutant["line"]}", () => {{',
        f"  // Mutant: {str(mutant.get('before', '')).strip()} -> {str(mutant.get('after', '')).strip()}",
        f"  assert.deepEqual({func_name}({args}), {expected_js});",
        "});",
        "",
    ]
    return "\n".join(lines)


def synthesize_test(
    repo: Path,
    mutant: dict[str, Any],
    sandbox: BaseSandbox,
    scratch_root: Path,
    timeout: int = 5,
) -> dict[str, Any]:
    rel_file = mutant.get("file", "")
    file_path = repo / rel_file
    try:
        source = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return _fallback("could not read target file")
    if file_path.suffix in {".ts", ".tsx"}:
        return _fallback("TypeScript test synthesis requires a runtime loader")
    func_name = mutant.get("func_name")
    func_args = list(mutant.get("func_args") or [])
    if not func_name or not func_args:
        return _fallback("could not find enclosing function")
    if not re.search(rf"\bexport\b[^\n]*\b{re.escape(func_name)}\b", source) and not re.search(
        r"\b(?:module\.)?exports\b", source
    ):
        return _fallback("function is not exported")
    boundary = None
    if mutant.get("operator") == "compare":
        boundary = _boundary_value(mutant, func_args)
        if boundary is None:
            return _fallback("could not infer boundary argument")
    template = _find_call_template(repo, func_name, func_args) or {}
    values: list[Any] = []
    for arg in func_args:
        if boundary is not None and arg == boundary[0]:
            values.append(boundary[1])
            continue
        raw = template.get(arg)
        if raw is None:
            return _fallback(
                "no call template found" if not template else f"no value for argument {arg}"
            )
        ok, value = _parse_literal(raw)
        if not ok:
            return _fallback(f"non-literal test argument {arg}")
        values.append(value)
    kind, extension = _module_kind(repo, rel_file, source)
    ok, expected = _probe_original(repo, rel_file, func_name, values, kind, sandbox, timeout)
    if not ok:
        return _fallback("could not probe original behavior")
    test_dir_rel = _test_dir_rel(repo)
    test_code = _build_test(kind, func_name, rel_file, test_dir_rel, mutant, values, expected)
    if test_code is None:
        return _fallback("could not serialise expected result")
    test_filename = f"mutante_{mutant['id'].lower()}_line_{mutant['line']}{extension}"
    test_rel = f"{test_dir_rel}/{test_filename}" if test_dir_rel else test_filename
    verification = {
        "passed_on_original": False,
        "failed_on_mutant": False,
        "attempts": 1,
        "reason": "",
    }
    original_copy = None
    mutant_copy = None
    try:
        original_copy = _copy_repo(repo, scratch_root)
        test_path = original_copy / test_rel
        test_path.parent.mkdir(parents=True, exist_ok=True)
        test_path.write_text(test_code, encoding="utf-8")
        code, timed_out, output = _run_single_test(original_copy, test_rel, sandbox, timeout)
        if timed_out or code != 0:
            verification["reason"] = "candidate test failed on original repo"
            verification["output_tail"] = (output or "")[-600:]
            return {
                "suggested_test": test_code,
                "test_verified": False,
                "test_verification": verification,
            }
        verification["passed_on_original"] = True
        mutant_copy = _copy_repo(repo, scratch_root)
        (mutant_copy / rel_file).write_text(mutant["_mutated_source"], encoding="utf-8")
        mutant_test = mutant_copy / test_rel
        mutant_test.parent.mkdir(parents=True, exist_ok=True)
        mutant_test.write_text(test_code, encoding="utf-8")
        code, timed_out, output = _run_single_test(mutant_copy, test_rel, sandbox, timeout)
        if not timed_out and code != 0:
            verification["failed_on_mutant"] = True
            verification["reason"] = "verified"
            return {
                "suggested_test": test_code,
                "test_verified": True,
                "test_verification": verification,
            }
        if timed_out:
            verification["reason"] = "candidate test timed out on mutant"
        else:
            verification["reason"] = "candidate test also passed on mutant"
        verification["output_tail"] = (output or "")[-600:]
        return {
            "suggested_test": test_code,
            "test_verified": False,
            "test_verification": verification,
        }
    finally:
        for path in (original_copy, mutant_copy):
            if path is not None:
                shutil.rmtree(path.parent, ignore_errors=True)


def verify_test_candidate(
    repo: Path,
    mutant: dict[str, Any],
    test_code: str,
    sandbox: BaseSandbox,
    scratch_root: Path,
    timeout: int = 5,
    test_name_hint: str = "llm",
) -> dict[str, Any]:
    rel_file = mutant.get("file", "")
    try:
        source = (repo / rel_file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        source = ""
    kind, extension = _module_kind(repo, rel_file, source)
    test_dir_rel = _test_dir_rel(repo)
    filename = f"mutante_{test_name_hint}{extension}"
    test_rel = f"{test_dir_rel}/{filename}" if test_dir_rel else filename
    verification: dict[str, Any] = {
        "passed_on_original": False,
        "failed_on_mutant": False,
        "attempts": 1,
        "reason": "",
        "output_tail": "",
    }
    original_copy = None
    mutant_copy = None
    try:
        original_copy = _copy_repo(repo, scratch_root)
        test_path = original_copy / test_rel
        test_path.parent.mkdir(parents=True, exist_ok=True)
        test_path.write_text(test_code, encoding="utf-8")
        code, timed_out, output = _run_single_test(original_copy, test_rel, sandbox, timeout)
        if timed_out or code != 0:
            verification["reason"] = "candidate test failed on original repo"
            verification["output_tail"] = (output or "")[-600:]
            return verification
        verification["passed_on_original"] = True
        mutant_copy = _copy_repo(repo, scratch_root)
        (mutant_copy / rel_file).write_text(mutant["_mutated_source"], encoding="utf-8")
        mutant_test = mutant_copy / test_rel
        mutant_test.parent.mkdir(parents=True, exist_ok=True)
        mutant_test.write_text(test_code, encoding="utf-8")
        code, timed_out, output = _run_single_test(mutant_copy, test_rel, sandbox, timeout)
        if not timed_out and code != 0:
            verification["failed_on_mutant"] = True
            verification["reason"] = "verified"
        elif timed_out:
            verification["reason"] = "candidate test timed out on mutant"
        else:
            verification["reason"] = "candidate test also passed on mutant"
        verification["output_tail"] = (output or "")[-600:]
        return verification
    finally:
        for path in (original_copy, mutant_copy):
            if path is not None:
                shutil.rmtree(path.parent, ignore_errors=True)
