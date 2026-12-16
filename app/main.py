"""FastAPI entry point for Mutante."""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .runner import AnalysisError, analyze

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(
    title="Mutante",
    description="Mutation testing reports for Python repos",
    version="0.1.0",
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

JOBS: dict[str, dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()


class AnalyzeRequest(BaseModel):
    url: str = ""
    sample: bool = False
    max_mutants: int | None = Field(default=None, ge=1, le=40)
    timeout_per_mutant: int | None = Field(default=None, ge=1, le=60)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _update_job(job_id: str, **fields: Any) -> None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job:
            job.update(fields)
            job["updated_at"] = time.time()


def _progress_for(job_id: str):
    def progress(stage: str, message: str, done: int, total: int) -> None:
        _update_job(
            job_id,
            stage=stage,
            message=message,
            progress={"done": done, "total": total},
        )

    return progress


def _run_job(job_id: str, request: AnalyzeRequest) -> None:
    _update_job(
        job_id, status="running", stage="starting", message="Starting analysis…"
    )
    try:
        result = analyze(
            url=request.url,
            progress=_progress_for(job_id),
            max_mutants=request.max_mutants,
            timeout_per_mutant=request.timeout_per_mutant,
            sample=request.sample,
        )
        _update_job(
            job_id,
            status="done",
            stage="done",
            result=result,
            message="Analysis complete.",
        )
    except AnalysisError as exc:
        _update_job(
            job_id,
            status="error",
            stage="error",
            message=exc.message,
            error=exc.message,
            error_output=exc.output,
        )
    except Exception as exc:  # noqa: BLE001
        _update_job(
            job_id,
            status="error",
            stage="error",
            message="Unexpected error while analyzing the repository.",
            error=f"{type(exc).__name__}: {exc}",
        )


@app.post("/api/analyze")
def create_analysis(request: AnalyzeRequest) -> dict[str, str]:
    if not request.sample and not request.url.strip():
        raise HTTPException(
            status_code=400,
            detail="Provide a public GitHub URL or select the sample repo.",
        )
    job_id = uuid.uuid4().hex[:10]
    now = time.time()
    with JOBS_LOCK:
        JOBS[job_id] = {
            "id": job_id,
            "status": "queued",
            "stage": "queued",
            "message": "Queued…",
            "progress": {"done": 0, "total": 0},
            "created_at": now,
            "updated_at": now,
            "result": None,
            "error": None,
            "error_output": "",
        }
    thread = threading.Thread(target=_run_job, args=(job_id, request), daemon=True)
    thread.start()
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        return dict(job)
