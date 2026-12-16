"""Smoke-test a running Mutante deployment."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any

DEFAULT_BASE_URL = os.environ.get(
    "MUTANTE_BASE_URL",
    "http://localhost:" + os.environ.get("PORT", "8000"),
)


def _request(base: str, path: str, payload: dict[str, Any] | None = None) -> Any:
    url = base.rstrip("/") + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read().decode("utf-8")
        if response.headers.get("Content-Type", "").startswith("application/json"):
            return json.loads(body)
        return body


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    base = args.base_url
    try:
        health = _request(base, "/api/health")
        print("health:", json.dumps(health))
        if health.get("status") != "ok":
            print("health check failed", file=sys.stderr)
            return 1
        created = _request(base, "/api/analyze", {"sample": True})
        job_id = created["job_id"]
        deadline = time.monotonic() + args.timeout
        job: dict[str, Any] = {}
        while time.monotonic() < deadline:
            job = _request(base, f"/api/jobs/{job_id}")
            if job.get("status") in {"done", "error", "cancelled"}:
                break
            time.sleep(1)
        if job.get("status") != "done":
            print(
                f"job did not complete: {job.get('status')} {job.get('message')}",
                file=sys.stderr,
            )
            return 1
        result = job["result"]
        summary = result["summary"]
        print(
            f"score={summary['score']}% killed={summary['killed']} "
            f"survived={summary['survived']} total={summary['total']}"
        )
        if summary["total"] < 1:
            print("no mutants generated", file=sys.stderr)
            return 1
        tests = _request(base, f"/api/jobs/{job_id}/killing-tests")
        if "Verified killing tests" not in str(tests) and "test_" not in str(tests):
            print("killing tests download was empty", file=sys.stderr)
            return 1
        print("smoke test passed")
        return 0
    except (urllib.error.URLError, KeyError, json.JSONDecodeError) as exc:
        print(f"smoke test failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
