"""Secondary API routes: history, badges and localised Markdown export."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

from . import badge, github_integration, history, report
from .errors import AnalysisError
from .store import get_store

router = APIRouter()


class PRReviewRequest(BaseModel):
    job_id: str
    pr: str
    dry_run: bool = True
    create_issue: bool = False


@router.post("/api/github/pr-review")
def github_pr_review(request: PRReviewRequest) -> dict[str, Any]:
    job = get_store().get_job(request.job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    result = job.get("result")
    if not result:
        raise HTTPException(status_code=400, detail="Job has no completed result")
    try:
        response = github_integration.post_pr_review(result, request.pr, dry_run=request.dry_run)
        if request.create_issue and not request.dry_run:
            owner, repo, _number = github_integration.parse_pr_ref(request.pr)
            issue = github_integration.create_issue(result, f"{owner}/{repo}", dry_run=False)
            response["issue"] = issue
        return response
    except github_integration.GitHubError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    except AnalysisError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc


@router.get("/api/history")
def analysis_history(
    repo: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=200),
) -> dict[str, Any]:
    entries = history.list_history(get_store(), repo_url=repo, limit=limit)
    return {"history": entries}


@router.get("/api/badge/{job_id}.svg")
def score_badge(job_id: str) -> Response:
    job = get_store().get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    result = job.get("result") or {}
    if not result:
        raise HTTPException(status_code=404, detail="Job has no completed result")
    score = int((result.get("summary") or {}).get("score", 0))
    return Response(
        content=badge.render_badge_svg(score),
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get("/api/jobs/{job_id}/markdown")
def download_markdown(job_id: str, locale: str | None = Query(default=None)) -> Response:
    job = get_store().get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    result = job.get("result") or {}
    if not result:
        raise HTTPException(status_code=400, detail="Job has no completed result")
    content = report.render_markdown(result, locale=locale or result.get("locale"))
    return Response(
        content=content,
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="mutante-report-{job_id}.md"'},
    )
