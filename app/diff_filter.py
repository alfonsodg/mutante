"""Parse git diffs into changed line sets for incremental runs."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .errors import AnalysisError

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def parse_changed_lines(diff_text: str) -> dict[str, set[int]]:
    """Return added/modified new-side line numbers grouped by file path."""
    changed: dict[str, set[int]] = {}
    current: str | None = None
    for raw in (diff_text or "").splitlines():
        if raw.startswith("+++ "):
            target = raw[4:].strip()
            if target.startswith("b/"):
                target = target[2:]
            if target == "/dev/null":
                current = None
                continue
            current = target
            changed.setdefault(current, set())
            continue
        if raw.startswith("--- ") or current is None:
            continue
        match = HUNK_RE.match(raw)
        if not match:
            continue
        start = int(match.group(1))
        count = int(match.group(2)) if match.group(2) is not None else 1
        if count > 0:
            changed[current].update(range(start, start + count))
    return {path: lines for path, lines in changed.items() if lines}


def changed_lines_since(repo: Path, ref: str) -> dict[str, set[int]]:
    """Compute changed lines relative to a git ref inside a repository."""
    if not ref or ref.startswith("-"):
        raise AnalysisError("Invalid git base reference for incremental mode.")
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "diff", "--unified=0", "--no-color", ref, "--"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AnalysisError(f"Could not compute the diff against {ref}.") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[-400:]
        raise AnalysisError(
            f"Could not compute the diff against {ref}. Is the base ref available?",
            detail,
        )
    return parse_changed_lines(result.stdout)
