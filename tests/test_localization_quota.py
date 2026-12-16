import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import ingest, main, report, runner, security, store
from app.errors import AnalysisError
from app.sandbox import RunResult

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "mutante-demo"


def test_spanish_report_localization(monkeypatch):
    monkeypatch.setenv("MUTANTE_LLM_ENABLED", "0")
    monkeypatch.setenv("MUTANTE_CACHE", "0")
    result = runner.analyze(
        url=None,
        progress=lambda *args: None,
        sample=True,
        max_mutants=3,
        timeout_per_mutant=5,
        synth_enabled=False,
        locale="es",
    )
    assert result["locale"] == "es"
    assert "Puntuación de mutación" in result["markdown_report"]
    assert "# Informe de Mutante" in result["markdown_report"]
    assert "Resumen ejecutivo" in result["markdown_report"]
    assert "Todas las pruebas siguen pasando" in result["markdown_report"]
    assert (
        "Suite débil" in result["summary"]["verdict"]
        or "Necesita atención" in result["summary"]["verdict"]
        or "Suite sólida" in result["summary"]["verdict"]
    )


def test_api_locale_and_markdown_export(tmp_path, monkeypatch):
    monkeypatch.setenv("MUTANTE_DB_PATH", str(tmp_path / "jobs.db"))
    monkeypatch.setenv("MUTANTE_RATE_LIMIT", "0")
    main.reset_manager()
    store.reset_stores()
    security.reset_rate_limiter()

    def fake_analyze(*args, **kwargs):
        result = runner.analyze(
            url=None,
            progress=lambda *a: None,
            sample=True,
            max_mutants=1,
            timeout_per_mutant=5,
            synth_enabled=False,
            locale=kwargs.get("locale"),
        )
        return result

    monkeypatch.setattr(main, "analyze", fake_analyze)
    try:
        with TestClient(main.app) as client:
            response = client.post("/api/analyze", json={"sample": True, "locale": "es"})
            assert response.status_code == 200
            job_id = response.json()["job_id"]
            for _ in range(100):
                job = client.get(f"/api/jobs/{job_id}").json()
                if job["status"] in {"done", "error"}:
                    break
                time.sleep(0.1)
            assert job["status"] == "done", job
            markdown = client.get(f"/api/jobs/{job_id}/markdown?locale=es")
            assert markdown.status_code == 200
            assert "Puntuación de mutación" in markdown.text
    finally:
        main.reset_manager()
        store.reset_stores()


def test_api_key_authentication_and_daily_quota(tmp_path, monkeypatch):
    monkeypatch.setenv("MUTANTE_DB_PATH", str(tmp_path / "jobs.db"))
    monkeypatch.setenv("MUTANTE_RATE_LIMIT", "0")
    monkeypatch.setenv("MUTANTE_API_KEYS", "secret123")
    monkeypatch.setenv("MUTANTE_QUOTA_DAILY", "1")
    main.reset_manager()
    store.reset_stores()
    security.reset_rate_limiter()

    def fake_analyze(*args, **kwargs):
        return {
            "repo_url": "local: demo",
            "summary": {"score": 50, "killed": 1, "survived": 1, "total": 2, "valid": 2},
            "mutants": [],
        }

    monkeypatch.setattr(main, "analyze", fake_analyze)
    try:
        with TestClient(main.app) as client:
            missing = client.post("/api/analyze", json={"sample": True})
            assert missing.status_code == 401
            first = client.post(
                "/api/analyze",
                json={"sample": True},
                headers={"X-API-Key": "secret123"},
            )
            assert first.status_code == 200
            second = client.post(
                "/api/analyze",
                json={"sample": True},
                headers={"X-API-Key": "secret123"},
            )
            assert second.status_code == 429
            assert "quota" in second.json()["detail"].lower()
    finally:
        main.reset_manager()
        store.reset_stores()


def test_private_repo_allowlist_and_token(monkeypatch):
    monkeypatch.setenv("MUTANTE_ALLOW_PRIVATE", "1")
    monkeypatch.setenv("MUTANTE_PRIVATE_REPOS", "acme/private")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_testtoken123456")
    assert (
        security.private_clone_token("https://github.com/acme/private.git") == "ghp_testtoken123456"
    )
    assert security.private_clone_token("https://github.com/acme/public.git") is None
    monkeypatch.setenv("MUTANTE_ALLOW_PRIVATE", "0")
    assert security.private_clone_token("https://github.com/acme/private.git") is None


def test_clone_repo_uses_auth_header_for_private_token(tmp_path, monkeypatch):
    captured = {}

    def fake_run(self, cmd, cwd, timeout, env=None, cancel_event=None):
        captured["cmd"] = cmd
        (Path(cwd) / "repo").mkdir(parents=True, exist_ok=True)
        return RunResult(0, "cloned")

    monkeypatch.setattr(ingest.LocalSandbox, "run", fake_run)
    dest = ingest.clone_repo(
        "https://github.com/acme/private.git",
        tmp_path,
        timeout=10,
        token="ghp_secret_token",
    )
    assert dest.is_dir()
    cmd = captured["cmd"]
    assert "-c" in cmd
    assert any("http.extraHeader=AUTHORIZATION: basic" in part for part in cmd)
    assert "ghp_secret_token" not in " ".join(cmd)


def test_clone_repo_fetches_ref_and_redacts_token_on_error(tmp_path, monkeypatch):
    commands = []

    def fake_run(self, cmd, cwd, timeout, env=None, cancel_event=None):
        commands.append(list(cmd))
        if "clone" in cmd:
            (Path(cwd) / "repo").mkdir(parents=True, exist_ok=True)
        return RunResult(0, "ok")

    monkeypatch.setattr(ingest.LocalSandbox, "run", fake_run)
    dest = ingest.clone_repo(
        "https://github.com/acme/private.git",
        tmp_path,
        timeout=10,
        token="ghp_secret_token",
        ref="refs/pull/7/head",
    )
    assert dest.is_dir()
    assert any("refs/pull/7/head" in part for part in commands[1])
    assert "FETCH_HEAD" in commands[2]

    def failing_run(self, cmd, cwd, timeout, env=None, cancel_event=None):
        return RunResult(1, "fatal: repository not found ghp_secret_token")

    monkeypatch.setattr(ingest.LocalSandbox, "run", failing_run)
    with pytest.raises(AnalysisError) as excinfo:
        ingest.clone_repo(
            "https://github.com/acme/private.git",
            tmp_path,
            timeout=10,
            token="ghp_secret_token",
        )
    assert "GITHUB_TOKEN" in excinfo.value.message
    assert "ghp_secret_token" not in (excinfo.value.output or "")


def test_validate_git_ref_rejects_option_injection():
    with pytest.raises(AnalysisError):
        ingest.validate_git_ref("--upload-pack=evil")
    with pytest.raises(AnalysisError):
        ingest.validate_git_ref("refs/../main")
    assert ingest.validate_git_ref("refs/pull/7/head") == "refs/pull/7/head"


def test_call_swap_explanation_is_not_duplicated_and_is_localised():
    mutant = {
        "operator": "call_swap",
        "before": "max(a, b)",
        "after": "min(a, b)",
        "file": "mod.py",
        "line": 3,
        "extra": {},
    }
    english, _ = report.explain(mutant, locale="en")
    assert english.count("All tests still pass") == 1
    spanish, _ = report.explain(mutant, locale="es")
    assert "Todas las pruebas siguen pasando" in spanish
    assert "resultado distinto" in spanish
