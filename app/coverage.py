"""Coverage-guided mutant selection using coverage.py."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

from .adapters.base import LanguageAdapter
from .errors import CancelledError
from .execution import test_env
from .sandbox import BaseSandbox


def collect_coverage(
    repo: Path,
    adapter: LanguageAdapter,
    sandbox: BaseSandbox,
    timeout: int,
    temp_root: Path,
    cancel_event: threading.Event | None,
) -> tuple[dict[str, set[int]] | None, str | None]:
    if adapter.name != "python":
        return None, "Coverage-guided selection is only supported for Python repos."
    data_file = temp_root / "coverage.data"
    json_file = temp_root / "coverage.json"
    cmd = [
        sys.executable,
        "-m",
        "coverage",
        "run",
        f"--data-file={data_file}",
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "--disable-warnings",
    ]
    result = sandbox.run(cmd, repo, timeout, test_env(repo), cancel_event)
    if result.cancelled:
        raise CancelledError()
    if result.timed_out or result.code != 0:
        return None, "Coverage run failed; falling back to all candidate lines."
    json_cmd = [
        sys.executable,
        "-m",
        "coverage",
        "json",
        f"--data-file={data_file}",
        "-o",
        str(json_file),
    ]
    result = sandbox.run(json_cmd, repo, 30, test_env(repo), cancel_event)
    if result.code != 0 or not json_file.exists():
        return (
            None,
            "Could not read coverage JSON; falling back to all candidate lines.",
        )
    try:
        data = json.loads(json_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, "Malformed coverage JSON; falling back to all candidate lines."
    covered: dict[str, set[int]] = {}
    for raw_path, info in (data.get("files") or {}).items():
        rel = str(raw_path).replace("\\", "/")
        if rel.startswith("./"):
            rel = rel[2:]
        covered[rel] = {int(line) for line in info.get("executed_lines", [])}
    return covered, None
