"""FastAPI entry point for Mutante."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import threading
import uuid
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import api_extra, github_integration, history, report
from .config import env_str
from .errors import AnalysisError
from .jobs import JobManager
from .runner import analyze
from .sandbox import get_sandbox
from .security import (
    get_concurrency_limiter,
    get_rate_limiter,
    reset_concurrency_limiter,
)
from .store import JobStore, get_store

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
VERSION = "0.2.0"

app = FastAPI(
    title="Mutante",
    description="Mutation testing reports for Python and JavaScript repos",
    version=VERSION,
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.include_router(api_extra.router)

_manager: JobManager | None = None
_manager_lock = threading.Lock()
_job_clients: dict[str, str] = {}
_job_clients_lock = threading.Lock()


def _release_job_client(job_id: str) -> None:
    with _job_clients_lock:
        client = _job_clients.pop(job_id, None)
    if client is not None:
        get_concurrency_limiter().release(client)


class AnalyzeRequest(BaseModel):
    url: str = ""
    sample: bool = False
    max_mutants: int | None = Field(default=None, ge=1, le=40)
    timeout_per_mutant: int | None = Field(default=None, ge=1, le=60)
    operators: list[str] | None = None
    use_coverage: bool | None = None
    synth: bool | None = None
    sandbox: str | None = None
    workers: int | None = Field(default=None, ge=1, le=8)
    locale: str | None = None


class PRReviewRequest(BaseModel):
    job_id: str
    pr: str
    dry_run: bool = True
    create_issue: bool = False


def _store() -> JobStore:
    return get_store()


def _execute_job(
    job_id: str, payload: dict[str, Any], cancel_event: threading.Event
) -> dict[str, Any]:
    store = _store()

    def progress(stage: str, message: str, done: int, total: int) -> None:
        store.update_job(
            job_id,
            stage=stage,
            message=message,
            progress={"done": done, "total": total},
        )

    operators = payload.get("operators")
    try:
        result = analyze(
            url=payload.get("url", ""),
            progress=progress,
            max_mutants=payload.get("max_mutants"),
            timeout_per_mutant=payload.get("timeout_per_mutant"),
            sample=bool(payload.get("sample")),
            operators=set(operators) if operators else None,
            use_coverage=payload.get("use_coverage"),
            cancel_event=cancel_event,
            synth_enabled=payload.get("synth"),
            sandbox_backend=payload.get("sandbox"),
            workers=payload.get("workers"),
            locale=payload.get("locale"),
        )
        try:
            history.attach_history(result, store, job_id)
            result["markdown_report"] = report.render_markdown(
                result, locale=result.get("locale")
            )
        except Exception:  # noqa: BLE001
            pass
        github_meta = payload.get("github")
        if github_meta:
            github_integration.notify_webhook_result(result, github_meta)
        return result
    finally:
        _release_job_client(job_id)


def get_manager() -> JobManager:
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = JobManager(_store(), _execute_job)
            _manager.start()
        return _manager


def reset_manager() -> None:
    global _manager
    with _manager_lock:
        if _manager is not None:
            _manager.shutdown()
        _manager = None
    with _job_clients_lock:
        _job_clients.clear()
    reset_concurrency_limiter()


@app.middleware("http")
async def security_headers(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.method not in {"GET", "HEAD", "OPTIONS"} and origin:
        host = request.headers.get("host", "")
        origin_host = urlparse(origin).netloc
        allowed = {
            item.strip()
            for item in env_str("MUTANTE_ALLOWED_ORIGINS", "").split(",")
            if item.strip()
        }
        if origin_host != host and origin not in allowed:
            return JSONResponse(
                status_code=403,
                content={"detail": "Cross-origin request rejected."},
            )
    response = await call_next(request)
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
        "base-uri 'self'; form-action 'self'",
    )
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    return response


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health() -> dict[str, Any]:
    manager = get_manager()
    return {
        "status": "ok",
        "version": VERSION,
        "sandbox": get_sandbox().describe(),
        "queue": manager.stats(),
    }


def _client_key(http_request: Request) -> str:
    """Resolve the client identity from the proxy's rightmost XFF entry.

    Nginx appends the real peer address to any client-supplied header, so the
    last entry cannot be spoofed by the caller.
    """
    forwarded = http_request.headers.get("x-forwarded-for", "")
    if forwarded:
        parts = [part.strip() for part in forwarded.split(",") if part.strip()]
        if parts:
            return parts[-1]
    return http_request.client.host if http_request.client else "unknown"


@app.post("/api/analyze")
def create_analysis(request: AnalyzeRequest, http_request: Request) -> dict[str, Any]:
    if not request.sample and not request.url.strip():
        raise HTTPException(
            status_code=400,
            detail="Provide a public GitHub URL or select the sample repo.",
        )
    api_keys = {
        item.strip()
        for item in env_str("MUTANTE_API_KEYS", "").split(",")
        if item.strip()
    }
    if api_keys:
        provided = http_request.headers.get("x-api-key", "").strip()
        if provided not in api_keys:
            raise HTTPException(
                status_code=401, detail="Missing or invalid API key."
            )
        quota_raw = env_str("MUTANTE_QUOTA_DAILY", "20")
        if quota_raw != "0":
            try:
                quota_limit = max(1, int(quota_raw))
            except ValueError:
                quota_limit = 20
            allowed_quota, used = _store().consume_quota(provided, quota_limit)
            if not allowed_quota:
                raise HTTPException(
                    status_code=429,
                    detail=(
                        f"Daily quota exceeded ({used}/{quota_limit} analyses). "
                        "Try again tomorrow."
                    ),
                )
    client = _client_key(http_request)
    limit_raw = env_str("MUTANTE_RATE_LIMIT", "20")
    if limit_raw != "0":
        allowed, retry_after = get_rate_limiter().allow(client)
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="Too many analysis requests. Try again shortly.",
                headers={"Retry-After": str(max(1, int(retry_after)))},
            )
    concurrency = get_concurrency_limiter()
    if not concurrency.acquire(client):
        raise HTTPException(
            status_code=429,
            detail="Too many concurrent analyses for this client. Wait for one to finish.",
            headers={"Retry-After": "5"},
        )
    store = _store()
    job_id = ""
    try:
        manager = get_manager()
        store.cleanup_expired()
        job_id = uuid.uuid4().hex[:10]
        payload = request.model_dump()
        store.create_job(job_id, payload=payload)
        with _job_clients_lock:
            _job_clients[job_id] = client
        position = manager.submit(job_id, payload)
        if position > 1:
            store.update_job(
                job_id,
                message=f"Queued (position {position})…",
            )
    except Exception:
        concurrency.release(client)
        with _job_clients_lock:
            _job_clients.pop(job_id, None)
        raise
    return {"job_id": job_id}


@app.get("/api/jobs")
def list_jobs(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    return {"jobs": _store().list_jobs(limit=limit)}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    job = _store().get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    manager = get_manager()
    position = manager.queue_position(job_id)
    if position is not None:
        job["queue_position"] = position
    return job


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict[str, Any]:
    manager = get_manager()
    if _store().get_job(job_id, include_result=False) is None:
        raise HTTPException(status_code=404, detail="Job not found")
    was_pending = manager.queue_position(job_id) is not None
    cancelled = manager.cancel(job_id)
    if cancelled and was_pending:
        _release_job_client(job_id)
    job = _store().get_job(job_id)
    return {"cancelled": cancelled, "job": job}


@app.get("/api/jobs/{job_id}/killing-tests")
def download_killing_tests(job_id: str) -> Response:
    job = _store().get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    result = job.get("result") or {}
    content = result.get("killing_tests") or "# No verified killing tests were generated.\n"
    return Response(
        content=content,
        media_type="text/x-python",
        headers={
            "Content-Disposition": (f'attachment; filename="mutante-killing-tests-{job_id}.py"')
        },
    )


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request) -> StreamingResponse:
    store = _store()
    if store.get_job(job_id, include_result=False) is None:
        raise HTTPException(status_code=404, detail="Job not found")
    try:
        last_id = int(request.headers.get("last-event-id") or "0")
    except ValueError:
        last_id = 0

    async def stream() -> AsyncIterator[str]:
        nonlocal last_id
        terminal_sent = False
        while True:
            events = store.get_events(job_id, after_id=last_id)
            for event in events:
                last_id = int(event["id"])
                data = json.dumps(event["data"])
                yield f"id: {last_id}\nevent: {event['type']}\ndata: {data}\n\n"
            job = store.get_job(job_id, include_result=False)
            if job is None:
                break
            if job["status"] in {"done", "error", "cancelled"} and not events:
                if not terminal_sent:
                    yield (f"event: done\ndata: {json.dumps(job)}\n\n")
                    terminal_sent = True
                break
            if await request.is_disconnected():
                break
            await asyncio.sleep(0.15)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/webhooks/github")
async def github_webhook(request: Request) -> dict[str, Any]:
    secret = env_str("GITHUB_WEBHOOK_SECRET", "")
    if not secret:
        raise HTTPException(status_code=503, detail="GitHub webhook is not configured.")
    body = await request.body()
    signature = request.headers.get("x-hub-signature-256", "")
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise HTTPException(status_code=401, detail="Invalid webhook signature.")
    event = request.headers.get("x-github-event", "")
    try:
        payload = json.loads(body or b"{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc
    if event == "ping":
        return {"ok": True, "pong": True}
    if event != "pull_request":
        return {"ignored": f"unsupported event: {event}"}
    action = payload.get("action")
    if action not in {"opened", "synchronize", "reopened"}:
        return {"ignored": f"unsupported action: {action}"}
    pr = payload.get("pull_request") or {}
    repo = payload.get("repository") or {}
    head = pr.get("head") or {}
    clone_url = repo.get("clone_url") or (head.get("repo") or {}).get("clone_url")
    if not clone_url:
        raise HTTPException(status_code=400, detail="Missing repository clone URL.")
    meta = {
        "owner": repo.get("full_name"),
        "pr": pr.get("number"),
        "sha": head.get("sha"),
        "base": (pr.get("base") or {}).get("ref"),
        "head_ref": head.get("ref"),
    }
    client = f"github:{meta['owner']}"
    concurrency = get_concurrency_limiter()
    if not concurrency.acquire(client):
        return {"accepted": False, "ignored": "concurrency limit reached"}
    job_id = ""
    try:
        manager = get_manager()
        store = _store()
        store.cleanup_expired()
        job_id = uuid.uuid4().hex[:10]
        job_payload = {"url": clone_url, "github": meta}
        store.create_job(job_id, payload=job_payload)
        with _job_clients_lock:
            _job_clients[job_id] = client
        manager.submit(job_id, job_payload)
        try:
            github_integration.post_status({}, meta, state="pending")
        except Exception:  # noqa: BLE001
            pass
    except Exception:
        concurrency.release(client)
        with _job_clients_lock:
            _job_clients.pop(job_id, None)
        raise
    return {"accepted": True, "job_id": job_id}


@app.post("/api/github/pr-review")
def github_pr_review(request: PRReviewRequest) -> dict[str, Any]:
    job = _store().get_job(request.job_id)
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


def run() -> None:  # pragma: no cover - uvicorn entry point
    import uvicorn  # noqa: PLC0415

    uvicorn.run(
        "app.main:app",
        host=env_str("HOST", "0.0.0.0"),
        port=int(env_str("PORT", "8000")),
    )


__all__ = ["app", "get_manager", "reset_manager"]
