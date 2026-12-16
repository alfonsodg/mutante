"""GitHub PR review comments and issue creation for surviving mutants."""

from __future__ import annotations

import hashlib
import re
from typing import Any

import httpx

from .config import env_str
from .security import redact_secrets

PR_REF_RE = re.compile(r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)#(\d+)$")
PR_URL_RE = re.compile(
    r"^https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/(\d+)/?$"
)
HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


class GitHubError(Exception):
    def __init__(self, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def parse_pr_ref(ref: str) -> tuple[str, str, int]:
    ref = (ref or "").strip()
    match = PR_REF_RE.match(ref)
    if not match:
        match = PR_URL_RE.match(ref)
    if not match:
        raise GitHubError(
            "PR reference must look like owner/repo#123 or a GitHub pull URL.", 400
        )
    return match.group(1), match.group(2), int(match.group(3))


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def parse_changed_lines(files: list[dict[str, Any]]) -> dict[str, set[int]]:
    changed: dict[str, set[int]] = {}
    for entry in files:
        filename = str(entry.get("filename", ""))
        patch = entry.get("patch") or ""
        lines = changed.setdefault(filename, set())
        new_line = 0
        for raw in patch.splitlines():
            hunk = HUNK_RE.match(raw)
            if hunk:
                new_line = int(hunk.group(1))
                continue
            if raw.startswith("+") and not raw.startswith("+++"):
                lines.add(new_line)
                new_line += 1
            elif raw.startswith("-") and not raw.startswith("---"):
                continue
            elif raw.startswith(" "):
                new_line += 1
    return changed


def run_marker(result: dict[str, Any]) -> str:
    survivors = [m for m in result.get("mutants", []) if m.get("status") == "survived"]
    digest = hashlib.sha256()
    digest.update(str(result.get("repo_url", "")).encode())
    for mutant in sorted(
        survivors, key=lambda m: (m.get("file", ""), m.get("line", 0))
    ):
        digest.update(str(mutant.get("diff", "")).encode())
    return f"<!-- mutante:run:{digest.hexdigest()[:16]} -->"


def _comment_body(result: dict[str, Any], mutant: dict[str, Any], marker: str) -> str:
    verified = " (verified killing test)" if mutant.get("test_verified") else ""
    test = (mutant.get("suggested_test") or "").rstrip()
    return (
        f"{marker}\n"
        f"**Mutante survivor {mutant.get('id')}** — "
        f"`{mutant.get('before', '').strip()}` -> "
        f"`{mutant.get('after', '').strip()}`\n\n"
        f"{mutant.get('explanation', '')}\n\n"
        f"```diff\n{mutant.get('diff', '').rstrip()}\n```\n\n"
        f"**Suggested test{verified}**\n\n"
        f"```python\n{test}\n```\n"
    )


def _request(
    client: httpx.Client,
    method: str,
    url: str,
    token: str,
    **kwargs: Any,
) -> Any:
    try:
        response = client.request(method, url, headers=_headers(token), **kwargs)
    except httpx.HTTPError as exc:
        raise GitHubError(f"GitHub request failed: {type(exc).__name__}") from exc
    if response.status_code == 401:
        raise GitHubError("GitHub token is missing, invalid or expired.", 401)
    if response.status_code == 403:
        raise GitHubError(
            "GitHub rejected the request (forbidden or rate limited).", 403
        )
    if response.status_code == 404:
        raise GitHubError("GitHub repository or pull request was not found.", 404)
    if response.status_code >= 400:
        detail = redact_secrets(response.text[:300])
        raise GitHubError(f"GitHub returned {response.status_code}: {detail}", 502)
    if response.status_code == 204:
        return None
    return response.json()


def build_pr_review_payload(
    result: dict[str, Any],
    files: list[dict[str, Any]],
) -> dict[str, Any]:
    marker = run_marker(result)
    changed = parse_changed_lines(files)
    comments: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    survivors = [m for m in result.get("mutants", []) if m.get("status") == "survived"]
    for mutant in survivors:
        rel = mutant.get("file", "")
        line = int(mutant.get("line", 0))
        if rel in changed and line in changed[rel]:
            comments.append(
                {
                    "path": rel,
                    "line": line,
                    "side": "RIGHT",
                    "body": _comment_body(result, mutant, marker),
                }
            )
        else:
            unmatched.append(mutant)

    summary = [
        f"{marker}",
        "## Mutante mutation report",
        "",
        f"Repository: `{result.get('repo_url', '')}`",
        f"Mutation score: **{result.get('summary', {}).get('score', 0)}%** "
        f"({result.get('summary', {}).get('killed', 0)} killed / "
        f"{result.get('summary', {}).get('total', 0)} total)",
        "",
    ]
    if unmatched:
        summary.append("### Survivors outside the changed lines")
        summary.append("")
        for mutant in unmatched:
            summary.append(
                f"- `{mutant.get('file')}:{mutant.get('line')}` "
                f"`{mutant.get('before', '').strip()}` -> "
                f"`{mutant.get('after', '').strip()}`"
            )
            summary.append("")
            summary.append(f"  {mutant.get('explanation', '')}")
            summary.append("")
            summary.append("```python")
            summary.append((mutant.get("suggested_test") or "").rstrip())
            summary.append("```")
            summary.append("")
    if not survivors:
        summary.append("No surviving mutants — every injected mutation was killed.")
    return {
        "event": "COMMENT",
        "body": "\n".join(summary).strip() + "\n",
        "comments": comments,
        "marker": marker,
    }


def post_pr_review(
    result: dict[str, Any],
    pr_ref: str,
    dry_run: bool = True,
    token: str | None = None,
    client: httpx.Client | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    owner, repo, number = parse_pr_ref(pr_ref)
    api = (base_url or env_str("GITHUB_API_URL", "https://api.github.com")).rstrip("/")
    owns_client = client is None
    http = client or httpx.Client(timeout=20)
    try:
        files_url = f"{api}/repos/{owner}/{repo}/pulls/{number}/files?per_page=100"
        if dry_run:
            if client is None and not token and not env_str("GITHUB_TOKEN"):
                # Offline dry-run: caller supplied files via result metadata? build empty
                payload = build_pr_review_payload(result, [])
                return {
                    "dry_run": True,
                    "pr": f"{owner}/{repo}#{number}",
                    "payload": payload,
                    "posted": False,
                }
        effective_token = token or env_str("GITHUB_TOKEN")
        if not effective_token:
            raise GitHubError(
                "GITHUB_TOKEN is not configured; set it server-side to contact GitHub.",
                400,
            )
        files = _request(http, "GET", files_url, effective_token)
        payload = build_pr_review_payload(
            result, files if isinstance(files, list) else []
        )
        if dry_run:
            return {
                "dry_run": True,
                "pr": f"{owner}/{repo}#{number}",
                "payload": payload,
                "posted": False,
            }

        marker = payload["marker"]
        existing_url = (
            f"{api}/repos/{owner}/{repo}/pulls/{number}/comments?per_page=100"
        )
        existing = _request(http, "GET", existing_url, effective_token)
        already = {
            (c.get("path"), c.get("line") or c.get("original_line"))
            for c in (existing or [])
            if marker in (c.get("body") or "")
        }
        comments = [
            c for c in payload["comments"] if (c["path"], c["line"]) not in already
        ]
        if not comments:
            return {
                "dry_run": False,
                "pr": f"{owner}/{repo}#{number}",
                "posted": False,
                "skipped_duplicates": True,
                "payload": payload,
            }
        review_url = f"{api}/repos/{owner}/{repo}/pulls/{number}/reviews"
        body = {
            "event": payload["event"],
            "body": payload["body"],
            "comments": comments,
        }
        created = _request(http, "POST", review_url, effective_token, json=body)
        return {
            "dry_run": False,
            "pr": f"{owner}/{repo}#{number}",
            "posted": True,
            "review_id": created.get("id") if isinstance(created, dict) else None,
            "inline_comments": len(comments),
            "payload": payload,
        }
    finally:
        if owns_client:
            http.close()


def create_issue(
    result: dict[str, Any],
    repo: str,
    token: str | None = None,
    dry_run: bool = True,
    client: httpx.Client | None = None,
    base_url: str | None = None,
    labels: list[str] | None = None,
) -> dict[str, Any]:
    if "/" not in repo:
        raise GitHubError("Repository must look like owner/repo.", 400)
    owner, name = repo.split("/", 1)
    marker = run_marker(result)
    title = f"Mutante: {result.get('summary', {}).get('survived', 0)} surviving mutants in {result.get('repo_url', 'repository')}"
    body = f"{marker}\n\n{result.get('markdown_report', '')}"
    payload = {
        "title": title,
        "body": body,
        "labels": labels or ["mutante"],
    }
    if dry_run:
        return {"dry_run": True, "repo": repo, "payload": payload, "posted": False}
    effective_token = token or env_str("GITHUB_TOKEN")
    if not effective_token:
        raise GitHubError("GITHUB_TOKEN is not configured.", 400)
    api = (base_url or env_str("GITHUB_API_URL", "https://api.github.com")).rstrip("/")
    owns_client = client is None
    http = client or httpx.Client(timeout=20)
    try:
        created = _request(
            http,
            "POST",
            f"{api}/repos/{owner}/{name}/issues",
            effective_token,
            json=payload,
        )
        return {
            "dry_run": False,
            "repo": repo,
            "posted": True,
            "issue_url": created.get("html_url") if isinstance(created, dict) else None,
            "payload": payload,
        }
    finally:
        if owns_client:
            http.close()

def post_status(
    result: dict[str, Any] | None,
    meta: dict[str, Any],
    state: str = "success",
    description: str | None = None,
    context: str = "mutante/mutation-score",
    target_url: str | None = None,
    token: str | None = None,
    client: httpx.Client | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    """Post a GitHub commit status for a webhook-triggered PR analysis."""
    owner = meta.get("owner") or ""
    sha = meta.get("sha") or ""
    if "/" not in owner or not sha:
        raise GitHubError("Webhook metadata is missing owner or head SHA.", 400)
    effective_token = token or env_str("GITHUB_TOKEN")
    if not effective_token:
        raise GitHubError("GITHUB_TOKEN is not configured.", 400)
    if description is None:
        if result is None:
            description = "Mutante is analyzing this pull request."
        else:
            summary = result.get("summary") or {}
            description = (
                f"Mutation score {summary.get('score', 0)}% — "
                f"{summary.get('killed', 0)} killed, "
                f"{summary.get('survived', 0)} survived"
            )
    description = description[:140]
    api = (base_url or env_str("GITHUB_API_URL", "https://api.github.com")).rstrip("/")
    payload: dict[str, Any] = {
        "state": state,
        "description": description,
        "context": context,
    }
    target = target_url or env_str("MUTANTE_PUBLIC_URL", "")
    if target:
        payload["target_url"] = target
    owns_client = client is None
    http = client or httpx.Client(timeout=20)
    try:
        created = _request(
            http,
            "POST",
            f"{api}/repos/{owner}/statuses/{sha}",
            effective_token,
            json=payload,
        )
        return {
            "posted": True,
            "state": state,
            "context": context,
            "status_id": created.get("id") if isinstance(created, dict) else None,
        }
    finally:
        if owns_client:
            http.close()

def notify_webhook_result(result: dict[str, Any], meta: dict[str, Any]) -> None:
    """Post the final commit status (and optional PR review) for a webhook run."""
    try:
        score = int((result.get("summary") or {}).get("score", 0))
        min_score = int(env_str("MUTANTE_STATUS_MIN_SCORE", "70"))
        state = "success" if score >= min_score else "failure"
        post_status(result, meta, state=state)
    except Exception:  # noqa: BLE001
        pass
    if env_str("MUTANTE_WEBHOOK_COMMENT", "") in {"1", "true", "True"}:
        owner = meta.get("owner") or ""
        pr = meta.get("pr")
        if "/" in owner and pr:
            try:
                post_pr_review(result, f"{owner}#{pr}", dry_run=False)
            except Exception:  # noqa: BLE001
                pass

