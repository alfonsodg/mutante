import json

import httpx
import pytest

from app import github_integration as gh


def _result():
    return {
        "repo_url": "https://github.com/owner/repo",
        "summary": {"score": 50, "killed": 1, "survived": 1, "total": 2},
        "mutants": [
            {
                "id": "M1",
                "file": "pkg/pricing.py",
                "line": 13,
                "status": "survived",
                "before": "days > 30",
                "after": "days >= 30",
                "diff": "--- a/pkg/pricing.py\n+++ b/pkg/pricing.py\n@@ -11 +11 @@\n-    if days > 30:\n+    if days >= 30:",
                "explanation": "Boundary at day 30 is not tested.",
                "suggested_test": "def test_boundary():\n    assert apply_discount(100, 30) == 100\n",
                "test_verified": True,
            },
            {
                "id": "M2",
                "file": "pkg/other.py",
                "line": 99,
                "status": "survived",
                "before": "a + b",
                "after": "a - b",
                "diff": "--- a/pkg/other.py\n+++ b/pkg/other.py\n@@ -99 +99 @@\n-    return a + b\n+    return a - b",
                "explanation": "Arithmetic is not asserted.",
                "suggested_test": "def test_other():\n    pass\n",
                "test_verified": False,
            },
        ],
        "markdown_report": "# Mutante report\n",
    }


def test_parse_pr_ref():
    assert gh.parse_pr_ref("owner/repo#12") == ("owner", "repo", 12)
    assert gh.parse_pr_ref("https://github.com/owner/repo/pull/7") == ("owner", "repo", 7)
    with pytest.raises(gh.GitHubError):
        gh.parse_pr_ref("not-a-pr")


def test_parse_changed_lines():
    files = [
        {
            "filename": "pkg/pricing.py",
            "patch": "@@ -10,3 +10,4 @@\n ctx\n-    if days > 30:\n+    if days >= 30:\n+    x = 1\n ctx2",
        }
    ]
    changed = gh.parse_changed_lines(files)
    assert changed["pkg/pricing.py"] == {11, 12}


def test_build_review_payload_inline_and_summary():
    files = [
        {
            "filename": "pkg/pricing.py",
            "patch": "@@ -13,1 +13,1 @@\n-    if days > 30:\n+    if days >= 30:",
        }
    ]
    payload = gh.build_pr_review_payload(_result(), files)
    assert len(payload["comments"]) == 1
    comment = payload["comments"][0]
    assert comment["path"] == "pkg/pricing.py"
    assert comment["line"] == 13
    assert "verified killing test" in comment["body"]
    assert payload["marker"] in comment["body"]
    assert "pkg/other.py:99" in payload["body"]
    assert "Survivors outside the changed lines" in payload["body"]


def test_post_pr_review_dry_run_without_token():
    response = gh.post_pr_review(_result(), "owner/repo#3", dry_run=True, token="")
    assert response["dry_run"] is True
    assert response["posted"] is False
    assert response["payload"]["marker"].startswith("<!-- mutante:run:")


def test_post_pr_review_posts_inline_comments():
    calls = []

    def handler(request):
        calls.append(request)
        if request.method == "GET" and "/files" in request.url.path:
            return httpx.Response(
                200,
                json=[
                    {
                        "filename": "pkg/pricing.py",
                        "patch": "@@ -13,1 +13,1 @@\n-    if days > 30:\n+    if days >= 30:",
                    }
                ],
            )
        if request.method == "GET" and "/comments" in request.url.path:
            return httpx.Response(200, json=[])
        if request.method == "POST" and "/reviews" in request.url.path:
            body = json.loads(request.content)
            assert len(body["comments"]) == 1
            return httpx.Response(200, json={"id": 42})
        return httpx.Response(404, json={})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    response = gh.post_pr_review(
        _result(),
        "owner/repo#3",
        dry_run=False,
        token="secret-token",
        client=client,
        base_url="https://api.example.invalid",
    )
    assert response["posted"] is True
    assert response["review_id"] == 42
    assert response["inline_comments"] == 1
    assert all(request.headers["Authorization"] == "Bearer secret-token" for request in calls)


def test_post_pr_review_idempotent_duplicate_skip():
    result = _result()
    marker = gh.run_marker(result)

    def handler(request):
        if "/files" in request.url.path:
            return httpx.Response(
                200,
                json=[
                    {
                        "filename": "pkg/pricing.py",
                        "patch": "@@ -13,1 +13,1 @@\n+    if days >= 30:",
                    }
                ],
            )
        if "/comments" in request.url.path:
            return httpx.Response(
                200,
                json=[{"path": "pkg/pricing.py", "line": 13, "body": marker}],
            )
        return httpx.Response(500, json={})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    response = gh.post_pr_review(
        result,
        "owner/repo#3",
        dry_run=False,
        token="t",
        client=client,
        base_url="https://api.example.invalid",
    )
    assert response["posted"] is False
    assert response["skipped_duplicates"] is True


@pytest.mark.parametrize(
    ("status", "expected"),
    [(401, 401), (403, 403), (404, 404), (500, 502)],
)
def test_post_pr_review_error_statuses(status, expected):
    def handler(request):
        return httpx.Response(status, json={"message": "error"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(gh.GitHubError) as excinfo:
        gh.post_pr_review(
            _result(),
            "owner/repo#3",
            dry_run=False,
            token="secret-token",
            client=client,
            base_url="https://api.example.invalid",
        )
    assert excinfo.value.status == expected
    assert "secret-token" not in excinfo.value.message


def test_post_pr_review_requires_token():
    with pytest.raises(gh.GitHubError) as excinfo:
        gh.post_pr_review(
            _result(),
            "owner/repo#3",
            dry_run=False,
            token="",
            client=httpx.Client(
                transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[]))
            ),
            base_url="https://api.example.invalid",
        )
    assert "GITHUB_TOKEN" in excinfo.value.message


def test_create_issue_dry_run_and_post():
    dry = gh.create_issue(_result(), "owner/repo", dry_run=True)
    assert dry["posted"] is False
    assert dry["payload"]["labels"] == ["mutante"]

    def handler(request):
        assert request.method == "POST"
        return httpx.Response(201, json={"html_url": "https://github.com/owner/repo/issues/9"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    response = gh.create_issue(
        _result(),
        "owner/repo",
        token="t",
        dry_run=False,
        client=client,
        base_url="https://api.example.invalid",
    )
    assert response["posted"] is True
    assert response["issue_url"].endswith("/issues/9")
    with pytest.raises(gh.GitHubError):
        gh.create_issue(_result(), "badrepo", dry_run=True)
