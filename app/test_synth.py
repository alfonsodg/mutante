"""Generate and verify tests that kill surviving mutants."""

from __future__ import annotations

import ast
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from .execution import link_dependencies, python_path
from .sandbox import BaseSandbox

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


def _test_env(repo: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("PYTEST_ADDOPTS", None)
    env["PYTHONPATH"] = python_path(repo)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _module_constants(tree: ast.Module) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                try:
                    values[target.id] = ast.literal_eval(node.value)
                except (ValueError, SyntaxError):
                    continue
    return values


def _resolve_literal(text: str, constants: dict[str, Any]) -> Any:
    text = text.strip()
    if text in constants:
        return constants[text]
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return None


def _find_function(tree: ast.Module, line: int) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    best: tuple[int, ast.FunctionDef | ast.AsyncFunctionDef] | None = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = getattr(node, "end_lineno", node.lineno)
            if node.lineno <= line <= end:
                if best is None or node.lineno > best[0]:
                    best = (node.lineno, node)
    return best[1] if best else None


def _function_args(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
) -> tuple[list[str], dict[str, str]]:
    args = [a.arg for a in func.args.args if a.arg not in {"self", "cls"}]
    defaults: dict[str, str] = {}
    default_nodes = func.args.defaults
    if default_nodes:
        offset = len(args) - len(default_nodes)
        for index, default in enumerate(default_nodes):
            try:
                defaults[args[offset + index]] = repr(ast.literal_eval(default))
            except (ValueError, SyntaxError):
                continue
    return args, defaults


def _find_call_template(repo: Path, func_name: str, func_args: list[str]) -> dict[str, str] | None:
    for test_file in sorted(repo.rglob("*.py")):
        if ".git" in test_file.parts:
            continue
        if not (test_file.name.startswith("test_") or test_file.name.endswith("_test.py")):
            continue
        try:
            source = test_file.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not isinstance(node.func, ast.Name) or node.func.id != func_name:
                continue
            values: dict[str, str] = {}
            for index, arg in enumerate(node.args):
                if index < len(func_args):
                    segment = ast.get_source_segment(source, arg)
                    if segment:
                        values[func_args[index]] = segment.strip()
            for keyword in node.keywords:
                if keyword.arg and keyword.arg in func_args:
                    segment = ast.get_source_segment(source, keyword.value)
                    if segment:
                        values[keyword.arg] = segment.strip()
            if values:
                return values
    return None


def _boundary_value(
    mutant: dict[str, Any], constants: dict[str, Any], func_args: list[str]
) -> tuple[str, Any] | None:
    if mutant.get("operator") != "compare":
        return None
    extra = mutant.get("extra") or {}
    left = str(extra.get("left", "")).strip()
    right = str(extra.get("right", "")).strip()
    if left in func_args:
        value = _resolve_literal(right, constants)
        if value is not None:
            return left, value
    if right in func_args:
        value = _resolve_literal(left, constants)
        if value is not None:
            return right, value
    return None


def _probe_expected(
    repo: Path,
    rel_file: str,
    func_name: str,
    values: list[Any],
    sandbox: BaseSandbox,
    timeout: int,
) -> tuple[bool, Any]:
    code = (
        "import importlib.util, json, sys\n"
        f"spec = importlib.util.spec_from_file_location('mutante_target', {rel_file!r})\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        f"fn = getattr(mod, {func_name!r})\n"
        f"print(json.dumps({{'result': repr(fn(*{values!r}))}}))\n"
    )
    result = sandbox.run(
        [sys.executable, "-c", code],
        cwd=repo,
        timeout=timeout,
        env=_test_env(repo),
    )
    if result.code != 0:
        return False, None
    for line in reversed(result.output.strip().splitlines()):
        try:
            data = json.loads(line)
            return True, data.get("result")
        except json.JSONDecodeError:
            continue
    return False, None


def _copy_repo(repo: Path, scratch_root: Path) -> Path:
    workdir = Path(tempfile.mkdtemp(prefix="synth-", dir=str(scratch_root)))
    dest = workdir / "repo"
    shutil.copytree(repo, dest, ignore=COPY_IGNORE)
    link_dependencies(repo, dest)
    return dest


def _run_single_test(
    repo_copy: Path,
    test_rel: str,
    sandbox: BaseSandbox,
    timeout: int,
) -> tuple[int, bool, str]:
    result = sandbox.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--disable-warnings",
            test_rel,
        ],
        cwd=repo_copy,
        timeout=timeout,
        env=_test_env(repo_copy),
    )
    return result.code, result.timed_out, result.output


def synthesize_test(
    repo: Path,
    mutant: dict[str, Any],
    sandbox: BaseSandbox,
    scratch_root: Path,
    timeout: int = 5,
) -> dict[str, Any]:
    """Return test_verified, test_verification, and possibly an improved test."""
    if Path(str(mutant.get("file", ""))).suffix in {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"}:
        from . import js_synth

        return js_synth.synthesize_test(repo, mutant, sandbox, scratch_root, timeout)
    fallback = {
        "test_verified": False,
        "test_verification": {
            "passed_on_original": False,
            "failed_on_mutant": False,
            "attempts": 0,
            "reason": "synthesis skipped for this mutation type",
        },
    }
    rel_file = mutant["file"]
    file_path = repo / rel_file
    try:
        source = file_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
    except (OSError, UnicodeDecodeError, SyntaxError):
        fallback["test_verification"]["reason"] = "could not parse target file"
        return fallback
    func = _find_function(tree, int(mutant["line"]))
    if func is None:
        fallback["test_verification"]["reason"] = "could not find enclosing function"
        return fallback
    func_args, defaults = _function_args(func)
    constants = _module_constants(tree)
    boundary = None
    if mutant.get("operator") == "compare":
        boundary = _boundary_value(mutant, constants, func_args)
        if boundary is None:
            fallback["test_verification"]["reason"] = "could not infer boundary argument"
            return fallback
    arg_name = boundary[0] if boundary else None
    boundary_val = boundary[1] if boundary else None
    template = _find_call_template(repo, func.name, func_args) or {}
    values: list[Any] = []
    for arg in func_args:
        if arg_name is not None and arg == arg_name:
            values.append(boundary_val)
            continue
        raw = template.get(arg) or defaults.get(arg)
        if raw is None:
            fallback["test_verification"]["reason"] = (
                "no call template found" if not template else f"no value for argument {arg}"
            )
            return fallback
        try:
            values.append(ast.literal_eval(raw))
        except (ValueError, SyntaxError):
            fallback["test_verification"]["reason"] = f"non-literal test argument {arg}"
            return fallback

    ok, expected_repr = _probe_expected(repo, rel_file, func.name, values, sandbox, timeout)
    if not ok or not isinstance(expected_repr, str):
        fallback["test_verification"]["reason"] = "could not probe original behavior"
        return fallback

    module_name = rel_file.removesuffix(".py").replace("/", ".")
    if module_name.startswith("src."):
        module_name = module_name[4:]
    test_name = f"test_kills_{func.name}_line_{mutant['line']}"
    test_code = (
        f"from {module_name} import {func.name}\n\n\n"
        f"def {test_name}():\n"
        f"    # Mutant: {mutant['before'].strip()} -> {mutant['after'].strip()}\n"
        f"    assert {func.name}(*{values!r}) == {expected_repr}\n"
    )
    test_filename = f"test_mutante_{mutant['id'].lower()}_line_{mutant['line']}.py"
    test_dir_rel = "tests"
    for candidate in sorted(repo.rglob("*.py")):
        if candidate.name.startswith("test_") and ".git" not in candidate.parts:
            test_dir_rel = candidate.parent.relative_to(repo).as_posix()
            break
    if test_dir_rel == ".":
        test_dir_rel = ""
    test_rel = f"{test_dir_rel}/{test_filename}" if test_dir_rel else test_filename

    attempts = 1
    verification = {
        "passed_on_original": False,
        "failed_on_mutant": False,
        "attempts": attempts,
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
        verification["reason"] = "candidate test also passed on mutant"
        return {
            "suggested_test": test_code,
            "test_verified": False,
            "test_verification": verification,
        }
    finally:
        for path in (original_copy, mutant_copy):
            if path is not None:
                shutil.rmtree(path.parent, ignore_errors=True)


def _test_rel_path(repo: Path, filename: str) -> str:
    test_dir_rel = "tests"
    for candidate in sorted(repo.rglob("*.py")):
        if candidate.name.startswith("test_") and ".git" not in candidate.parts:
            test_dir_rel = candidate.parent.relative_to(repo).as_posix()
            break
    if test_dir_rel == ".":
        test_dir_rel = ""
    return f"{test_dir_rel}/{filename}" if test_dir_rel else filename


def verify_test_candidate(
    repo: Path,
    mutant: dict[str, Any],
    test_code: str,
    sandbox: BaseSandbox,
    scratch_root: Path,
    timeout: int = 5,
    test_name_hint: str = "llm",
) -> dict[str, Any]:
    """Verify a candidate test passes on the original and fails on the mutant."""
    if Path(str(mutant.get("file", ""))).suffix in {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"}:
        from . import js_synth

        return js_synth.verify_test_candidate(
            repo,
            mutant,
            test_code,
            sandbox,
            scratch_root,
            timeout=timeout,
            test_name_hint=test_name_hint,
        )
    test_rel = _test_rel_path(repo, f"test_mutante_{test_name_hint}.py")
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
        (mutant_copy / mutant["file"]).write_text(mutant["_mutated_source"], encoding="utf-8")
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
