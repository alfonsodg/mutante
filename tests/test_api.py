import time

import pytest
from fastapi.testclient import TestClient

from app import main, security, store


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MUTANTE_DB_PATH", str(tmp_path / "jobs.db"))
    monkeypatch.setenv("MUTANTE_RATE_LIMIT", "0")
    monkeypatch.setenv("MUTANTE_MAX_CONCURRENT_JOBS", "1")
    main.reset_manager()
    store.reset_stores()
    security.reset_rate_limiter()
    with TestClient(main.app) as test_client:
        yield test_client
    main.reset_manager()
    store.reset_stores()


def _wait_done(client, job_id, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200
        job = response.json()
        if job["status"] in {"done", "error", "cancelled"}:
            return job
        time.sleep(0.2)
    raise AssertionError("job did not finish in time")


def test_health_and_index(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["sandbox"]["backend"] in {"local", "docker"}
    assert payload["queue"]["workers"] >= 1
    index = client.get("/")
    assert index.status_code == 200
    assert "Mutante" in index.text


def test_analyze_validation_and_404s(client):
    response = client.post("/api/analyze", json={"url": ""})
    assert response.status_code == 400
    assert client.get("/api/jobs/missing").status_code == 404
    assert client.post("/api/jobs/missing/cancel").status_code == 404
    assert client.get("/api/jobs/missing/events").status_code == 404
    assert client.get("/api/jobs/missing/killing-tests").status_code == 404
    assert (
        client.post(
            "/api/github/pr-review",
            json={"job_id": "missing", "pr": "owner/repo#1"},
        ).status_code
        == 404
    )


def test_analyze_job_lifecycle_and_endpoints(client):
    response = client.post(
        "/api/analyze",
        json={
            "sample": True,
            "max_mutants": 3,
            "timeout_per_mutant": 10,
            "synth": False,
        },
    )
    assert response.status_code == 200
    job_id = response.json()["job_id"]
    job = _wait_done(client, job_id)
    assert job["status"] == "done", job
    result = job["result"]
    assert result["summary"]["total"] == 3
    assert result["sandbox"]["backend"] in {"local", "docker"}

    jobs = client.get("/api/jobs?limit=5").json()["jobs"]
    assert any(item["id"] == job_id for item in jobs)
    assert "result" not in jobs[0]

    tests = client.get(f"/api/jobs/{job_id}/killing-tests")
    assert tests.status_code == 200
    assert "attachment" in tests.headers["content-disposition"]
    assert "def test_" in tests.text or "No verified" in tests.text

    events = client.get(f"/api/jobs/{job_id}/events")
    assert events.status_code == 200
    assert "event: progress" in events.text
    assert "event: done" in events.text

    cancel = client.post(f"/api/jobs/{job_id}/cancel")
    assert cancel.status_code == 200
    assert cancel.json()["cancelled"] is False

    preview = client.post(
        "/api/github/pr-review",
        json={"job_id": job_id, "pr": "owner/repo#1", "dry_run": True},
    )
    assert preview.status_code == 200
    preview_body = preview.json()
    assert preview_body["dry_run"] is True
    assert preview_body["payload"]["marker"].startswith("<!-- mutante:run:")
    bad_pr = client.post(
        "/api/github/pr-review",
        json={"job_id": job_id, "pr": "bad", "dry_run": True},
    )
    assert bad_pr.status_code == 400


def test_rate_limit_returns_429(tmp_path, monkeypatch):
    monkeypatch.setenv("MUTANTE_DB_PATH", str(tmp_path / "jobs.db"))
    monkeypatch.setenv("MUTANTE_RATE_LIMIT", "1")
    monkeypatch.setenv("MUTANTE_RATE_LIMIT_PER_MINUTE", "1")
    main.reset_manager()
    store.reset_stores()
    security.reset_rate_limiter()
    try:
        with TestClient(main.app) as test_client:
            first = test_client.post("/api/analyze", json={"url": "https://gitlab.com/not/allowed"})
            assert first.status_code == 200
            second = test_client.post(
                "/api/analyze", json={"url": "https://gitlab.com/not/allowed"}
            )
            assert second.status_code == 429
            assert "Retry-After" in second.headers
    finally:
        main.reset_manager()
        store.reset_stores()
        security.reset_rate_limiter()


def test_rate_limit_uses_forwarded_client(tmp_path, monkeypatch):
    monkeypatch.setenv("MUTANTE_DB_PATH", str(tmp_path / "jobs.db"))
    monkeypatch.setenv("MUTANTE_RATE_LIMIT", "1")
    monkeypatch.setenv("MUTANTE_RATE_LIMIT_PER_MINUTE", "1")
    main.reset_manager()
    store.reset_stores()
    security.reset_rate_limiter()
    try:
        with TestClient(main.app) as test_client:
            payload = {"url": "https://gitlab.com/not/allowed"}
            first = test_client.post(
                "/api/analyze", json=payload, headers={"X-Forwarded-For": "a.example"}
            )
            assert first.status_code == 200
            same = test_client.post(
                "/api/analyze", json=payload, headers={"X-Forwarded-For": "a.example"}
            )
            assert same.status_code == 429
            spoofed = test_client.post(
                "/api/analyze",
                json=payload,
                headers={"X-Forwarded-For": "spoof.example, a.example"},
            )
            assert spoofed.status_code == 429
            other = test_client.post(
                "/api/analyze",
                json=payload,
                headers={"X-Forwarded-For": "b.example"},
            )
            assert other.status_code == 200
    finally:
        main.reset_manager()
        store.reset_stores()
        security.reset_rate_limiter()


def test_security_headers_and_cross_origin_rejection(client):
    response = client.get("/api/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "default-src 'self'" in response.headers["content-security-policy"]

    blocked = client.post(
        "/api/analyze",
        json={"url": ""},
        headers={"Origin": "https://evil.example"},
    )
    assert blocked.status_code == 403
    same_origin = client.post(
        "/api/analyze",
        json={"url": ""},
        headers={"Origin": "http://testserver"},
    )
    assert same_origin.status_code == 400


def test_concurrency_limit_per_client(tmp_path, monkeypatch):
    import threading

    monkeypatch.setenv("MUTANTE_DB_PATH", str(tmp_path / "jobs.db"))
    monkeypatch.setenv("MUTANTE_RATE_LIMIT", "0")
    monkeypatch.setenv("MUTANTE_MAX_CONCURRENT_JOBS", "1")
    monkeypatch.setenv("MUTANTE_MAX_ACTIVE_PER_CLIENT", "1")
    main.reset_manager()
    store.reset_stores()
    security.reset_rate_limiter()
    gate = threading.Event()

    def slow_analyze(*args, **kwargs):
        gate.wait(5)
        raise main.AnalysisError("stopped for test")

    monkeypatch.setattr(main, "analyze", slow_analyze)
    try:
        with TestClient(main.app) as test_client:
            payload = {"sample": True, "max_mutants": 1}
            first = test_client.post(
                "/api/analyze", json=payload, headers={"X-Forwarded-For": "a.example"}
            )
            assert first.status_code == 200
            time.sleep(0.4)
            second = test_client.post(
                "/api/analyze", json=payload, headers={"X-Forwarded-For": "a.example"}
            )
            assert second.status_code == 429
            other = test_client.post(
                "/api/analyze", json=payload, headers={"X-Forwarded-For": "b.example"}
            )
            assert other.status_code == 200
            gate.set()
    finally:
        gate.set()
        main.reset_manager()
        store.reset_stores()
        security.reset_rate_limiter()


def test_github_pr_review_with_mock_token(client, monkeypatch):
    response = client.post(
        "/api/analyze",
        json={"sample": True, "max_mutants": 1, "timeout_per_mutant": 10, "synth": False},
    )
    job_id = response.json()["job_id"]
    job = _wait_done(client, job_id)
    assert job["status"] == "done"
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    called = {}

    def fake_post(result, pr, dry_run=True):
        called["pr"] = pr
        return {"dry_run": dry_run, "posted": False, "payload": {"marker": "<!-- x -->"}}

    monkeypatch.setattr(main.github_integration, "post_pr_review", fake_post)
    preview = client.post(
        "/api/github/pr-review",
        json={"job_id": job_id, "pr": "owner/repo#2", "dry_run": True},
    )
    assert preview.status_code == 200
    assert called["pr"] == "owner/repo#2"
