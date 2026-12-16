import hashlib
import hmac
import json
import time

import httpx
from fastapi.testclient import TestClient

from app import badge, github_integration, history, main, runner, security, store, webhooks


def test_mutation_cache_reuses_outcomes(tmp_path, monkeypatch):
    monkeypatch.setenv("MUTANTE_CACHE_PATH", str(tmp_path / "cache.db"))
    monkeypatch.setenv("MUTANTE_CACHE", "1")
    monkeypatch.setenv("MUTANTE_LLM_ENABLED", "0")
    first = runner.analyze(
        url=None,
        progress=lambda *args: None,
        sample=True,
        max_mutants=2,
        timeout_per_mutant=5,
        synth_enabled=False,
        workers=2,
    )
    second = runner.analyze(
        url=None,
        progress=lambda *args: None,
        sample=True,
        max_mutants=2,
        timeout_per_mutant=5,
        synth_enabled=False,
        workers=2,
    )
    assert first["settings"]["mutation_cache"]["hits"] == 0
    assert second["settings"]["mutation_cache"]["hits"] >= 1
    assert second["summary"]["score"] == first["summary"]["score"]
    assert second["settings"]["workers"] == 2


def test_history_comparison_tracks_fixed_and_new_survivors():
    prev = {
        "summary": {"score": 50, "killed": 1, "survived": 1, "total": 2, "valid": 2},
        "mutants": [
            {"status": "survived", "file": "a.py", "line": 1, "before": "x > 1", "after": "x >= 1"},
            {"status": "killed", "file": "a.py", "line": 5, "before": "y < 2", "after": "y <= 2"},
        ],
    }
    curr = {
        "summary": {"score": 50, "killed": 1, "survived": 1, "total": 2, "valid": 2},
        "mutants": [
            {"status": "killed", "file": "a.py", "line": 1, "before": "x > 1", "after": "x >= 1"},
            {
                "status": "survived",
                "file": "b.py",
                "line": 9,
                "before": "z == 0",
                "after": "z != 0",
            },
        ],
    }
    comparison = history.build_comparison(curr, prev, previous_job_id="prev1")
    assert comparison["delta"] == 0
    assert len(comparison["fixed_survivors"]) == 1
    assert comparison["new_survivors"][0]["file"] == "b.py"
    curr["comparison"] = comparison
    summary = history.executive_summary(curr)
    assert "previous run" in summary


def test_badge_svg_and_history_endpoint(tmp_path, monkeypatch):
    assert "50%" in badge.render_badge_svg(50)
    assert badge.score_color(90) != badge.score_color(10)

    monkeypatch.setenv("MUTANTE_DB_PATH", str(tmp_path / "jobs.db"))
    monkeypatch.setenv("MUTANTE_RATE_LIMIT", "0")
    main.reset_manager()
    store.reset_stores()
    security.reset_rate_limiter()
    fake_result = {
        "repo_url": "local: demo",
        "summary": {"score": 80, "killed": 4, "survived": 1, "total": 5, "valid": 5},
        "mutants": [],
    }

    def fake_analyze(*args, **kwargs):
        return json.loads(json.dumps(fake_result))

    monkeypatch.setattr(main, "analyze", fake_analyze)
    try:
        with TestClient(main.app) as client:
            job_id = client.post("/api/analyze", json={"sample": True}).json()["job_id"]
            for _ in range(100):
                job = client.get(f"/api/jobs/{job_id}").json()
                if job["status"] in {"done", "error"}:
                    break
                time.sleep(0.1)
            assert job["status"] == "done"
            assert job["result"]["executive_summary"]
            badge_response = client.get(f"/api/badge/{job_id}.svg")
            assert badge_response.status_code == 200
            assert "80%" in badge_response.text
            history_response = client.get("/api/history")
            assert history_response.status_code == 200
            entries = history_response.json()["history"]
            assert entries and entries[0]["job_id"] == job_id
    finally:
        main.reset_manager()
        store.reset_stores()


def _webhook_signature(secret: str, body: bytes) -> str:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def test_github_webhook_verifies_signature_and_queues_job(tmp_path, monkeypatch):
    monkeypatch.setenv("MUTANTE_DB_PATH", str(tmp_path / "jobs.db"))
    monkeypatch.setenv("MUTANTE_RATE_LIMIT", "0")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "topsecret")
    main.reset_manager()
    store.reset_stores()
    security.reset_rate_limiter()
    calls = []

    def fake_analyze(*args, **kwargs):
        return {
            "repo_url": "https://github.com/acme/widget",
            "summary": {"score": 90, "killed": 9, "survived": 1, "total": 10, "valid": 10},
            "mutants": [],
        }

    def fake_status(result, meta, state="success", **kwargs):
        calls.append(state)
        return {"posted": True}

    monkeypatch.setattr(main, "analyze", fake_analyze)
    monkeypatch.setattr(main.github_integration, "post_status", fake_status)
    payload = {
        "action": "opened",
        "repository": {
            "full_name": "acme/widget",
            "clone_url": "https://github.com/acme/widget.git",
        },
        "pull_request": {"number": 7, "head": {"sha": "abc123", "ref": "feature"}},
    }
    body = json.dumps(payload).encode()
    try:
        with TestClient(main.app) as client:
            bad = client.post(
                "/api/webhooks/github",
                content=body,
                headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": "sha256=bad"},
            )
            assert bad.status_code == 401
            good = client.post(
                "/api/webhooks/github",
                content=body,
                headers={
                    "X-GitHub-Event": "pull_request",
                    "X-Hub-Signature-256": _webhook_signature("topsecret", body),
                    "Content-Type": "application/json",
                },
            )
            assert good.status_code == 200
            job_id = good.json()["job_id"]
            for _ in range(100):
                job = client.get(f"/api/jobs/{job_id}").json()
                if job["status"] in {"done", "error"}:
                    break
                time.sleep(0.1)
            assert job["status"] == "done"
    finally:
        main.reset_manager()
        store.reset_stores()
    assert "pending" in calls
    assert "success" in calls


def test_github_webhook_ref_draft_and_duplicate_delivery(tmp_path, monkeypatch):
    monkeypatch.setenv("MUTANTE_DB_PATH", str(tmp_path / "jobs.db"))
    monkeypatch.setenv("MUTANTE_RATE_LIMIT", "0")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "topsecret")
    main.reset_manager()
    store.reset_stores()
    security.reset_rate_limiter()
    captured = []

    def fake_analyze(*args, **kwargs):
        captured.append(kwargs)
        return {
            "repo_url": "https://github.com/acme/widget",
            "summary": {"score": 90, "killed": 9, "survived": 1, "total": 10, "valid": 10},
            "mutants": [],
        }

    monkeypatch.setattr(main, "analyze", fake_analyze)
    monkeypatch.setattr(main.github_integration, "post_status", lambda *a, **k: {"posted": True})
    payload = {
        "action": "opened",
        "repository": {
            "full_name": "acme/widget",
            "clone_url": "https://github.com/acme/widget.git",
        },
        "pull_request": {"number": 7, "draft": False, "head": {"sha": "abc123", "ref": "feature"}},
    }
    body = json.dumps(payload).encode()
    headers = {
        "X-GitHub-Event": "pull_request",
        "X-Hub-Signature-256": _webhook_signature("topsecret", body),
        "X-GitHub-Delivery": "delivery-1",
        "Content-Type": "application/json",
    }
    try:
        with TestClient(main.app) as client:
            draft_body = json.dumps({**payload, "pull_request": {**payload["pull_request"], "draft": True}}).encode()
            draft = client.post(
                "/api/webhooks/github",
                content=draft_body,
                headers={
                    "X-GitHub-Event": "pull_request",
                    "X-Hub-Signature-256": _webhook_signature("topsecret", draft_body),
                    "X-GitHub-Delivery": "delivery-draft",
                },
            )
            assert draft.status_code == 200
            assert draft.json()["ignored"] == "draft pull request"
            first = client.post("/api/webhooks/github", content=body, headers=headers)
            assert first.status_code == 200
            assert first.json()["accepted"] is True
            second = client.post("/api/webhooks/github", content=body, headers=headers)
            assert second.status_code == 200
            assert second.json()["accepted"] is False
            assert second.json()["ignored"] == "duplicate delivery"
            job_id = first.json()["job_id"]
            for _ in range(100):
                job = client.get(f"/api/jobs/{job_id}").json()
                if job["status"] in {"done", "error"}:
                    break
                time.sleep(0.1)
            assert job["status"] == "done"
    finally:
        main.reset_manager()
        store.reset_stores()
    assert webhooks.pr_ref(payload) == "refs/pull/7/head"
    assert captured and captured[0]["ref"] == "refs/pull/7/head"


def test_post_status_posts_commit_status():
    captured = {}

    def handler(request):
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(201, json={"id": 42})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        result = github_integration.post_status(
            {"summary": {"score": 75, "killed": 3, "survived": 1}},
            {"owner": "acme/widget", "sha": "abc123"},
            state="success",
            token="t",
            client=client,
            base_url="https://example.invalid",
        )
    finally:
        client.close()
    assert result["posted"] is True
    assert captured["url"].endswith("/repos/acme/widget/statuses/abc123")
    assert captured["body"]["state"] == "success"
    assert "75%" in captured["body"]["description"]
