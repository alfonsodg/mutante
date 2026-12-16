import json
from pathlib import Path

import httpx
import pytest

from app import llm


def _client(handler):
    return llm.LLMClient(
        api_key="test-key",
        model="test-model",
        base_url="https://example.invalid/v1",
        timeout=1,
        transport=httpx.MockTransport(handler),
    )


def _response(content):
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": content}}]},
    )


def test_extract_json_plain_and_fenced():
    assert llm.extract_json('{"a": 1}') == {"a": 1}
    assert llm.extract_json('```json\n{"a": 2}\n```') == {"a": 2}
    with pytest.raises(llm.LLMError):
        llm.extract_json("not json")


def test_chat_json_valid_and_invalid():
    client = _client(lambda request: _response('{"ok": true}'))
    assert client.chat_json("system", "user") == {"ok": True}

    bad = _client(lambda request: _response("nope"))
    with pytest.raises(llm.LLMError):
        bad.chat_json("system", "user")

    malformed = _client(lambda request: httpx.Response(200, json={"x": 1}))
    with pytest.raises(llm.LLMError):
        malformed.chat_json("system", "user")


def test_chat_json_timeout_and_http_errors():
    def timeout_handler(request):
        raise httpx.TimeoutException("slow", request=request)

    with pytest.raises(llm.LLMError):
        _client(timeout_handler).chat_json("s", "u")

    def error_handler(request):
        return httpx.Response(401, json={"error": "bad"})

    with pytest.raises(llm.LLMError):
        _client(error_handler).chat_json("s", "u")


def test_generate_llm_mutants_validates_patches(tmp_path):
    source = (
        "def apply_discount(price, days):\n"
        "    if days > 30:\n"
        "        return price * 0.9\n"
        "    return price\n"
    )
    (tmp_path / "pricing.py").write_text(source, encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_pricing.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")

    proposals = {
        "mutations": [
            {
                "file": "pricing.py",
                "find": "if days > 30:",
                "replace": "if days >= 30:",
                "rationale": "off-by-one boundary",
            },
            {
                "file": "pricing.py",
                "find": "if days > 30:",
                "replace": "if days >= 30:",
                "rationale": "duplicate",
            },
            {
                "file": "../escape.py",
                "find": "x",
                "replace": "y",
                "rationale": "path traversal",
            },
            {
                "file": "tests/test_pricing.py",
                "find": "assert True",
                "replace": "assert False",
                "rationale": "test file",
            },
            {
                "file": "pricing.py",
                "find": "return price",
                "replace": "return (",
                "rationale": "invalid syntax",
            },
        ]
    }

    def handler(request):
        return _response(json.dumps(proposals))

    client = _client(handler)
    mutants = llm.generate_llm_mutants(tmp_path, 5, client)
    assert len(mutants) == 1
    mutant = mutants[0]
    assert mutant["source"] == "llm"
    assert mutant["rationale"] == "off-by-one boundary"
    assert mutant["operator"] == "llm"
    assert mutant["func_name"] == "apply_discount"
    assert "days >= 30" in mutant["_mutated_source"]

    existing = {mutants[0]["diff"]}
    assert llm.generate_llm_mutants(tmp_path, 5, client, existing_diffs=existing) == []


def test_generate_llm_mutants_missing_mutations_key(tmp_path):
    (tmp_path / "pricing.py").write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
    client = _client(lambda request: _response('{"nope": []}'))
    with pytest.raises(llm.LLMError):
        llm.generate_llm_mutants(tmp_path, 3, client)


def test_enhance_survivor_validates_schema():
    mutant = {
        "file": "pricing.py",
        "line": 3,
        "before": "days > 30",
        "after": "days >= 30",
        "diff": "--- a\n+++ b\n",
        "func_name": "apply_discount",
    }
    good = {
        "explanation": "Boundary at day 30 is untested.",
        "suggested_test": "def test_boundary():\n    assert True\n",
    }
    client = _client(lambda request: _response(json.dumps(good)))
    enhanced = llm.enhance_survivor(mutant, client)
    assert enhanced["llm_enhanced"] is True
    assert "def test_boundary" in enhanced["suggested_test"]

    bad = _client(lambda request: _response('{"explanation": "x", "suggested_test": "def ("}'))
    with pytest.raises(llm.LLMError):
        llm.enhance_survivor(mutant, bad)


def test_enhance_survivor_accepts_javascript_node_test():
    mutant = {
        "file": "pricing.js",
        "line": 2,
        "before": ">",
        "after": ">=",
        "diff": "--- a/pricing.js\n+++ b/pricing.js\n",
        "func_name": "applyDiscount",
    }
    good = {
        "explanation": "Boundary at day 30 is untested.",
        "suggested_test": (
            'import test from "node:test";\n'
            'import assert from "node:assert/strict";\n'
            'test("boundary", () => { assert.equal(1, 1); });\n'
        ),
    }
    client = _client(lambda request: _response(json.dumps(good)))
    enhanced = llm.enhance_survivor(mutant, client, language="javascript")
    assert enhanced["llm_enhanced"] is True
    assert "node:test" in enhanced["suggested_test"]

    bad = _client(
        lambda request: _response(
            json.dumps({"explanation": "x", "suggested_test": "def test_x(): pass"})
        )
    )
    with pytest.raises(llm.LLMError):
        llm.enhance_survivor(mutant, bad, language="javascript")


def test_default_model_id_is_pinned_1214():
    assert llm.DEFAULT_MODEL == "accounts/fireworks/models/deepseek-v4p1-flash-1214"


def test_llm_disabled_without_key(monkeypatch):
    monkeypatch.delenv("FIREWORKS_API_KEY", raising=False)
    monkeypatch.setenv("MUTANTE_LLM_ENABLED", "1")
    assert llm.llm_enabled() is False


def test_unconfigured_client_raises(monkeypatch):
    monkeypatch.delenv("FIREWORKS_API_KEY", raising=False)
    client = llm.LLMClient(api_key="")
    assert client.configured is False
    with pytest.raises(llm.LLMError):
        client.chat_json("s", "u")


def test_llm_budget_caps_calls():
    calls = []

    def handler(request):
        calls.append(1)
        return _response('{"ok": true}')

    client = llm.LLMClient(
        api_key="k",
        model="m",
        base_url="https://example.invalid/v1",
        timeout=1,
        transport=httpx.MockTransport(handler),
        max_calls=1,
    )
    assert client.chat_json("s", "u") == {"ok": True}
    with pytest.raises(llm.LLMError, match="budget"):
        client.chat_json("s", "u")
    assert len(calls) == 1


def test_generate_llm_mutants_uses_cache(tmp_path, monkeypatch):
    llm.clear_proposal_cache()
    monkeypatch.setenv("MUTANTE_LLM_CACHE", "1")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text("def f(x):\n    return x > 1\n", encoding="utf-8")
    calls = []

    def handler(request):
        calls.append(1)
        payload = {
            "mutations": [
                {
                    "file": "mod.py",
                    "find": "return x > 1",
                    "replace": "return x >= 1",
                    "rationale": "boundary",
                }
            ]
        }
        return _response(json.dumps(payload))

    client = llm.LLMClient(
        api_key="k",
        model="m",
        base_url="https://example.invalid/v1",
        timeout=1,
        transport=httpx.MockTransport(handler),
    )
    stats1 = {}
    stats2 = {}
    first = llm.generate_llm_mutants(repo, 2, client, stats=stats1)
    second = llm.generate_llm_mutants(repo, 2, client, stats=stats2)
    assert len(first) == 1
    assert len(second) == 1
    assert not stats1.get("cache_hit")
    assert stats2.get("cache_hit") is True
    assert len(calls) == 1


def test_refine_killing_test_validates_schema():
    mutant = {
        "file": "pricing.py",
        "line": 13,
        "before": "days > 30",
        "after": "days >= 30",
        "diff": "--- a/pricing.py\n+++ b/pricing.py\n",
        "func_name": "apply_discount",
    }
    good = _client(
        lambda request: _response(
            json.dumps(
                {
                    "explanation": "fixed boundary",
                    "suggested_test": "def test_day_30():\n    assert False\n",
                }
            )
        )
    )
    refined = llm.refine_killing_test(
        mutant,
        "def test_day_30():\n    assert True\n",
        {"reason": "candidate test also passed on mutant"},
        good,
    )
    assert refined["suggested_test"].startswith("def test_day_30")
    bad = _client(lambda request: _response('{"explanation": "x", "suggested_test": "nope"}'))
    with pytest.raises(llm.LLMError):
        llm.refine_killing_test(mutant, "", {}, bad)


def test_runner_falls_back_when_llm_fails(tmp_path, monkeypatch):
    from app import runner

    def broken_generate(*args, **kwargs):
        raise llm.LLMError("provider down")

    monkeypatch.setattr(llm, "generate_llm_mutants", broken_generate)
    client = llm.LLMClient(api_key="test", model="m", base_url="https://example.invalid/v1")
    result = runner.analyze(
        url=None,
        progress=lambda *a: None,
        sample=True,
        max_mutants=3,
        timeout_per_mutant=10,
        synth_enabled=False,
        llm_client=client,
    )
    assert result["settings"]["llm_enabled"] is False
    assert any("LLM mutations skipped" in warning for warning in result["warnings"])


def test_runner_uses_llm_mutants(tmp_path, monkeypatch):
    from app import runner

    repo = Path("samples/mutante-demo").resolve()
    source = (repo / "pricing.py").read_text(encoding="utf-8")
    mutant = {
        "id": "",
        "file": "pricing.py",
        "line": 13,
        "col": 0,
        "operator": "llm",
        "operator_label": "LLM realistic bug",
        "before": "if days > 30:",
        "after": "if days >= 30:",
        "diff": "--- a/pricing.py\n+++ b/pricing.py\n",
        "func_name": "apply_discount",
        "func_args": [],
        "extra": {},
        "source": "llm",
        "rationale": "off-by-one",
        "_mutated_source": source.replace("if days > 30:", "if days >= 30:", 1),
    }
    monkeypatch.setattr(llm, "generate_llm_mutants", lambda *a, **k: [dict(mutant)])
    monkeypatch.setattr(
        llm, "enhance_survivor", lambda *a, **k: (_ for _ in ()).throw(llm.LLMError("no"))
    )
    client = llm.LLMClient(api_key="test", model="m", base_url="https://example.invalid/v1")
    result = runner.analyze(
        url=None,
        progress=lambda *a: None,
        sample=True,
        max_mutants=3,
        timeout_per_mutant=10,
        synth_enabled=False,
        llm_client=client,
    )
    assert result["settings"]["llm_enabled"] is True
    assert any(m["source"] == "llm" for m in result["mutants"])
    assert any("LLM explanation skipped" in warning for warning in result["warnings"])
