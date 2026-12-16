"""GitHub webhook verification and payload helpers."""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

from .ingest import validate_git_ref


def verify_signature(secret: str, body: bytes, signature: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def pr_ref(payload: dict[str, Any]) -> str | None:
    """Return the git ref that points at the pull request head."""
    pr = payload.get("pull_request") or {}
    number = pr.get("number")
    if isinstance(number, int) and number > 0:
        return validate_git_ref(f"refs/pull/{number}/head")
    sha = (pr.get("head") or {}).get("sha")
    if isinstance(sha, str) and sha.strip():
        return validate_git_ref(sha)
    return None


def build_pr_meta(payload: dict[str, Any]) -> dict[str, Any]:
    pr = payload.get("pull_request") or {}
    repo = payload.get("repository") or {}
    head = pr.get("head") or {}
    return {
        "owner": repo.get("full_name"),
        "pr": pr.get("number"),
        "sha": head.get("sha"),
        "base": (pr.get("base") or {}).get("ref"),
        "head_ref": head.get("ref"),
        "ref": pr_ref(payload),
    }


def clone_url(payload: dict[str, Any]) -> str | None:
    pr = payload.get("pull_request") or {}
    repo = payload.get("repository") or {}
    head = pr.get("head") or {}
    return repo.get("clone_url") or (head.get("repo") or {}).get("clone_url")
