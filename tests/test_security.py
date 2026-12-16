import pytest

from app import security
from app.errors import AnalysisError


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/owner/repo",
        "https://gitlab.com/owner/repo",
        "https://github.com/owner/repo?x=1",
        "https://github.com/owner/repo#frag",
        "https://user:pass@github.com/owner/repo",
        "https://localhost/owner/repo",
        "https://" + ".".join(["127", "0", "0", "1"]) + "/owner/repo",
        "https://github.com/../repo",
        "file:///etc/passwd",
        "",
    ],
)
def test_validate_github_url_rejects_malicious(url):
    with pytest.raises(AnalysisError):
        security.validate_github_url(url)


def test_validate_github_url_normalizes():
    assert (
        security.validate_github_url("https://github.com/owner/repo")
        == "https://github.com/owner/repo.git"
    )
    assert (
        security.validate_github_url("https://github.com/owner/repo.git/")
        == "https://github.com/owner/repo.git"
    )


def test_redact_secrets_values_and_patterns(monkeypatch):
    monkeypatch.setenv("MY_API_TOKEN", "supersecretvalue123")
    text = "token=supersecretvalue123 and ghp_abcdefghijklmnopqrstuvwx"
    redacted = security.redact_secrets(text)
    assert "supersecretvalue123" not in redacted
    assert "ghp_abcdefghijklmnopqrstuvwx" not in redacted
    assert security.REDACTED in redacted


def test_resolve_inside_blocks_traversal(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    assert security.resolve_inside(root, "a.py") == (root / "a.py").resolve()
    with pytest.raises(AnalysisError):
        security.resolve_inside(root, "../outside.py")


def test_repo_limits(tmp_path):
    (tmp_path / "a.txt").write_text("x" * 100, encoding="utf-8")
    security.enforce_repo_limits(tmp_path, max_bytes=200, max_files=5)
    with pytest.raises(AnalysisError):
        security.enforce_repo_limits(tmp_path, max_bytes=10, max_files=5)
    with pytest.raises(AnalysisError):
        security.enforce_repo_limits(tmp_path, max_bytes=200, max_files=0)


def test_rate_limiter_bucket():
    limiter = security.RateLimiter(capacity=2, refill_per_second=1.0)
    assert limiter.allow("a", now=0.0)[0] is True
    assert limiter.allow("a", now=0.0)[0] is True
    allowed, retry = limiter.allow("a", now=0.0)
    assert allowed is False
    assert retry == pytest.approx(1.0)
    assert limiter.allow("a", now=1.0)[0] is True
    assert limiter.allow("b", now=0.0)[0] is True
