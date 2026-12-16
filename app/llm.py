"""Fireworks OpenAI-compatible LLM client and LLM mutation proposals."""

from __future__ import annotations

import ast
import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from . import mutator
from .config import env_bool, env_int, env_str

DEFAULT_BASE_URL = "https://api.fireworks.ai/inference/v1"
DEFAULT_MODEL = "accounts/fireworks/models/deepseek-v4p1-flash-1214"


class LLMError(Exception):
    pass


class LLMClient:
    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
        transport: httpx.BaseTransport | None = None,
        max_calls: int | None = None,
    ) -> None:
        self.api_key = api_key or env_str("FIREWORKS_API_KEY")
        self.model = model or env_str("MUTANTE_LLM_MODEL", DEFAULT_MODEL)
        self.base_url = (base_url or env_str("FIREWORKS_BASE_URL", DEFAULT_BASE_URL)).rstrip("/")
        self.timeout = timeout if timeout is not None else float(env_int("MUTANTE_LLM_TIMEOUT", 15))
        self.max_calls = (
            max_calls if max_calls is not None else env_int("MUTANTE_LLM_MAX_CALLS", 6, 0, 100)
        )
        self.calls = 0
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.api_key:
            raise LLMError("FIREWORKS_API_KEY is not configured.")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self.base_url}/chat/completions"
        last_error: Exception | None = None
        for _attempt in range(2):
            if self.max_calls and self.calls >= self.max_calls:
                raise LLMError("LLM call budget exhausted.")
            self.calls += 1
            try:
                with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                    response = client.post(url, headers=headers, json=payload)
                if response.status_code in {429, 500, 502, 503, 504}:
                    last_error = LLMError(f"Provider returned {response.status_code}")
                    continue
                if response.status_code >= 400:
                    raise LLMError(f"Provider returned {response.status_code}")
                return response.json()
            except httpx.TimeoutException as exc:
                last_error = LLMError("LLM request timed out")
                raise last_error from exc
            except httpx.HTTPError as exc:
                last_error = LLMError(f"LLM request failed: {type(exc).__name__}")
        raise last_error or LLMError("LLM request failed")

    def chat_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.2,
            "max_tokens": 1800,
            "response_format": {"type": "json_object"},
        }
        data = self._post(payload)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("Malformed LLM response envelope") from exc
        parsed = extract_json(content)
        if not isinstance(parsed, dict):
            raise LLMError("LLM response was not a JSON object")
        return parsed


_PROPOSAL_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()


def clear_proposal_cache() -> None:
    with _CACHE_LOCK:
        _PROPOSAL_CACHE.clear()


def _cache_get(key: str) -> dict[str, Any] | None:
    ttl = env_int("MUTANTE_LLM_CACHE_TTL", 3600, 0, 86400)
    now = time.time()
    with _CACHE_LOCK:
        entry = _PROPOSAL_CACHE.get(key)
        if entry is None:
            return None
        stored_at, data = entry
        if ttl == 0 or now - stored_at > ttl:
            _PROPOSAL_CACHE.pop(key, None)
            return None
        return json.loads(json.dumps(data))


def _cache_put(key: str, data: dict[str, Any]) -> None:
    max_entries = env_int("MUTANTE_LLM_CACHE_ENTRIES", 32, 0, 500)
    if max_entries <= 0:
        return
    with _CACHE_LOCK:
        if key not in _PROPOSAL_CACHE and len(_PROPOSAL_CACHE) >= max_entries:
            oldest = min(_PROPOSAL_CACHE, key=lambda k: _PROPOSAL_CACHE[k][0])
            _PROPOSAL_CACHE.pop(oldest, None)
        _PROPOSAL_CACHE[key] = (time.time(), json.loads(json.dumps(data)))


def extract_json(content: str) -> Any:
    text = (content or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError as exc:
                raise LLMError("Invalid JSON from LLM") from exc
        raise LLMError("Invalid JSON from LLM") from None


def _bounded_file_prompt(
    repo: Path, max_files: int = 3, max_chars: int = 5000
) -> tuple[str, set[str]]:
    chunks: list[str] = []
    allowed: set[str] = set()
    for path in mutator.iter_python_files(repo)[:max_files]:
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rel = path.relative_to(repo).as_posix()
        allowed.add(rel)
        numbered = "\n".join(
            f"{idx:4d}: {line}" for idx, line in enumerate(source.splitlines(), start=1)
        )
        chunks.append(f"### FILE: {rel}\n{numbered[:max_chars]}")
    return "\n\n".join(chunks), allowed


def generate_llm_mutants(
    repo: Path,
    max_mutants: int,
    client: LLMClient,
    existing_diffs: set[str] | None = None,
    stats: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if max_mutants <= 0:
        return []
    prompt_source, allowed_files = _bounded_file_prompt(repo)
    if not allowed_files:
        return []
    system_prompt = (
        "You are a mutation testing assistant. Propose realistic, subtle bugs for "
        "Python source files. Return strict JSON with key 'mutations', an array of "
        "objects {file, find, replace, rationale}. 'find' must be an exact unique "
        "substring of the file and 'replace' must be valid Python. Prefer semantic "
        "bugs: wrong boundary, swallowed exception, wrong fallback, missing check. "
        "Do not target tests. Return at most the requested number of mutations."
    )
    user_prompt = f"Propose at most {max_mutants} mutations for these files.\n\n{prompt_source}"
    cache_enabled = env_bool("MUTANTE_LLM_CACHE", True)
    cache_key = hashlib.sha256(
        f"{client.model}\n{max_mutants}\n{prompt_source}".encode("utf-8")
    ).hexdigest()
    data = _cache_get(cache_key) if cache_enabled else None
    if data is not None:
        if stats is not None:
            stats["cache_hit"] = True
    else:
        data = client.chat_json(system_prompt, user_prompt)
        if cache_enabled:
            _cache_put(cache_key, data)
    proposals = data.get("mutations")
    if not isinstance(proposals, list):
        raise LLMError("LLM JSON missing 'mutations' list")

    sources: dict[str, str] = {}
    for rel in allowed_files:
        try:
            sources[rel] = (repo / rel).read_text(encoding="utf-8")
        except OSError:
            continue

    known_diffs = set(existing_diffs or set())
    results: list[dict[str, Any]] = []
    for proposal in proposals:
        if len(results) >= max_mutants:
            break
        if not isinstance(proposal, dict):
            continue
        rel = str(proposal.get("file", "")).strip()
        find = proposal.get("find")
        replace = proposal.get("replace")
        rationale = str(proposal.get("rationale", "")).strip()
        if rel not in allowed_files or not isinstance(find, str) or not isinstance(replace, str):
            continue
        if not find or not replace or find == replace:
            continue
        source = sources.get(rel)
        if source is None or source.count(find) != 1:
            continue
        mutated = source.replace(find, replace, 1)
        try:
            ast.parse(mutated, filename=rel)
        except SyntaxError:
            continue
        line = source[: source.index(find)].count("\n") + 1
        diff = mutator.make_diff(source, mutated, rel)
        if not diff or diff in known_diffs:
            continue
        known_diffs.add(diff)
        func_name = _enclosing_function(source, line)
        results.append(
            {
                "id": "",
                "file": rel,
                "line": line,
                "col": 0,
                "operator": "llm",
                "operator_label": "LLM realistic bug",
                "before": find.strip(),
                "after": replace.strip(),
                "diff": diff,
                "func_name": func_name,
                "func_args": [],
                "extra": {"from_op": "llm", "to_op": "llm"},
                "source": "llm",
                "rationale": rationale,
                "_mutated_source": mutated,
            }
        )
    return results


def _enclosing_function(source: str, line: int) -> str | None:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    best: tuple[int, str] | None = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = getattr(node, "end_lineno", node.lineno)
            if node.lineno <= line <= end:
                if best is None or node.lineno > best[0]:
                    best = (node.lineno, node.name)
    return best[1] if best else None


def _parse_enhancement(data: dict[str, Any], language: str = "python") -> dict[str, Any]:
    explanation = data.get("explanation")
    suggested_test = data.get("suggested_test")
    if not isinstance(explanation, str) or not explanation.strip():
        raise LLMError("LLM explanation missing")
    if language == "javascript":
        if not isinstance(suggested_test, str) or "test(" not in suggested_test:
            raise LLMError("LLM suggested_test invalid")
        if "node:test" not in suggested_test:
            raise LLMError("LLM suggested_test must use node:test")
    else:
        if not isinstance(suggested_test, str) or "def test_" not in suggested_test:
            raise LLMError("LLM suggested_test invalid")
        try:
            ast.parse(suggested_test)
        except SyntaxError as exc:
            raise LLMError("LLM suggested_test is not valid Python") from exc
    return {
        "explanation": explanation.strip(),
        "suggested_test": suggested_test.strip() + "\n",
        "llm_enhanced": True,
    }


def enhance_survivor(
    mutant: dict[str, Any], client: LLMClient, language: str = "python"
) -> dict[str, Any]:
    if language == "javascript":
        test_rule = (
            "The test must be valid JavaScript using node:test and node:assert/strict "
            "matching the repository's module system."
        )
    else:
        test_rule = "The test must be valid Python pytest code."
    system_prompt = (
        "You explain surviving mutation testing mutants and write one test that "
        "kills the mutant. Return strict JSON with keys 'explanation' and "
        f"'suggested_test'. {test_rule}"
    )
    user_prompt = json.dumps(
        {
            "file": mutant.get("file"),
            "line": mutant.get("line"),
            "before": mutant.get("before"),
            "after": mutant.get("after"),
            "diff": mutant.get("diff"),
            "function": mutant.get("func_name"),
            "language": language,
        }
    )
    data = client.chat_json(system_prompt, user_prompt)
    return _parse_enhancement(data, language)


def refine_killing_test(
    mutant: dict[str, Any],
    previous_test: str,
    verification: dict[str, Any],
    client: LLMClient,
    language: str = "python",
) -> dict[str, Any]:
    if language == "javascript":
        test_rule = "The test must be valid JavaScript using node:test and node:assert/strict."
    else:
        test_rule = "The test must be valid Python pytest code."
    system_prompt = (
        "You repair a test for mutation testing. The test must pass on the "
        "original code and fail on the mutated code. Use the verification feedback "
        "to fix it. Return strict JSON with keys 'explanation' and "
        f"'suggested_test'. {test_rule}"
    )
    user_prompt = json.dumps(
        {
            "file": mutant.get("file"),
            "line": mutant.get("line"),
            "before": mutant.get("before"),
            "after": mutant.get("after"),
            "diff": mutant.get("diff"),
            "function": mutant.get("func_name"),
            "language": language,
            "previous_test": previous_test,
            "passed_on_original": verification.get("passed_on_original"),
            "failed_on_mutant": verification.get("failed_on_mutant"),
            "reason": verification.get("reason"),
            "output_tail": verification.get("output_tail", ""),
        }
    )
    data = client.chat_json(system_prompt, user_prompt)
    return _parse_enhancement(data, language)


def llm_enabled() -> bool:
    return env_bool("MUTANTE_LLM_ENABLED", False) and bool(env_str("FIREWORKS_API_KEY"))
