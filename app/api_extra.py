"""Secondary API routes: history, badges and localised Markdown export."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from . import badge, history, report
from .store import get_store

router = APIRouter()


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
