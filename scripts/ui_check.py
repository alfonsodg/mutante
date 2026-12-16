"""Playwright UI checks across desktop, tablet and mobile viewports."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
VIEWPORTS = {
    "mobile": {"width": 390, "height": 844},
    "tablet": {"width": 768, "height": 1024},
    "desktop": {"width": 1280, "height": 900},
}


def _wait_server(base_url: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(base_url + "/api/health", timeout=2) as resp:
                if resp.status == 200:
                    return
        except OSError:
            time.sleep(0.25)
    raise RuntimeError("server did not become ready")


def _start_server(port: int) -> subprocess.Popen:
    tmp = tempfile.mkdtemp(prefix="mutante-ui-")
    env = os.environ.copy()
    env["MUTANTE_DB_PATH"] = str(Path(tmp) / "jobs.db")
    env["MUTANTE_RATE_LIMIT"] = "0"
    env["MUTANTE_QUIET"] = "1"
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "localhost",
            "--port",
            str(port),
        ],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _check_overflow(page, label: str) -> None:
    overflow = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
    if overflow:
        raise AssertionError(f"horizontal overflow detected at {label}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--chromium", default=os.environ.get("CHROMIUM_PATH", ""))
    args = parser.parse_args()

    server = None
    base_url = args.base_url.rstrip("/")
    if not base_url:
        server = _start_server(args.port)
        base_url = f"http://localhost:{args.port}"
    try:
        _wait_server(base_url)
        with sync_playwright() as pw:
            launch_args = ["--no-sandbox"]
            browser = pw.chromium.launch(
                headless=True,
                executable_path=args.chromium or None,
                args=launch_args,
            )
            try:
                errors: list[str] = []
                context = browser.new_context(viewport=VIEWPORTS["desktop"])
                page = context.new_page()
                page.on(
                    "console", lambda msg: errors.append(msg.text) if msg.type == "error" else None
                )
                page.on("pageerror", lambda err: errors.append(str(err)))
                page.goto(base_url, wait_until="networkidle")
                _check_overflow(page, "desktop landing")
                page.click(".advanced summary")
                page.fill("#max-mutants", "8")
                page.click("#sample-btn")
                page.wait_for_selector("#results:not(.hidden)", timeout=120000)
                score = page.inner_text("#score-value")
                cards = page.locator(".mutant-card").count()
                assert score.endswith("%"), f"unexpected score text: {score}"
                assert cards >= 1, "expected survivor cards"
                assert page.locator(".operator-stat").count() >= 1
                verified = page.locator(".verified-badge").count()
                page.fill("#survivor-search", "days")
                page.wait_for_timeout(200)
                filtered = page.locator(".mutant-card").count()
                assert filtered >= 1, "search filter returned no cards"
                assert filtered <= cards
                page.fill("#survivor-search", "")
                page.select_option("#survivor-sort", "operator")
                page.wait_for_timeout(150)
                with page.expect_download() as download_info:
                    page.click("#export-md")
                download = download_info.value
                assert download.suggested_filename == "mutante-report.md"
                _check_overflow(page, "desktop results")
                print(
                    f"desktop ok: score={score} cards={cards} verified={verified}",
                    flush=True,
                )
                context.close()

                for label in ("tablet", "mobile"):
                    ctx = browser.new_context(viewport=VIEWPORTS[label])
                    pg = ctx.new_page()
                    pg.on(
                        "console",
                        lambda msg: errors.append(msg.text) if msg.type == "error" else None,
                    )
                    pg.on("pageerror", lambda err: errors.append(str(err)))
                    pg.goto(base_url, wait_until="networkidle")
                    _check_overflow(pg, f"{label} landing")
                    pg.wait_for_selector(".history-row", timeout=15000)
                    pg.locator(".history-row").first.click()
                    pg.wait_for_selector("#results:not(.hidden)", timeout=30000)
                    assert pg.locator(".mutant-card").count() >= 1
                    _check_overflow(pg, f"{label} results")
                    print(f"{label} ok", flush=True)
                    ctx.close()
                if errors:
                    print("console errors:", errors, file=sys.stderr)
                    return 1
            finally:
                browser.close()
        return 0
    finally:
        if server is not None:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()


if __name__ == "__main__":
    raise SystemExit(main())
