"""Python/pytest language adapter."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from .. import mutator
from .base import LanguageAdapter


class PythonAdapter(LanguageAdapter):
    name = "python"
    display_name = "Python + pytest"

    def test_files(self, repo: Path) -> list[Path]:
        files: list[Path] = []
        for path in sorted(repo.rglob("*.py")):
            if ".git" in path.parts or path.is_symlink():
                continue
            if path.name.startswith("test_") or path.name.endswith("_test.py"):
                files.append(path)
        return files

    def detect(self, repo: Path) -> bool:
        return bool(self.test_files(repo))

    def test_command(self, repo: Path) -> list[str]:
        return [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--disable-warnings",
        ]

    def generate_mutants(
        self,
        repo: Path,
        max_mutants: int = 20,
        operators: set[str] | None = None,
        covered_lines: dict[str, set[int]] | None = None,
        stats: dict[str, int] | None = None,
        changed_lines: dict[str, set[int]] | None = None,
    ) -> list[dict[str, Any]]:
        return mutator.generate_mutants(
            repo,
            max_mutants=max_mutants,
            operators=operators,
            covered_lines=covered_lines,
            stats=stats,
            changed_lines=changed_lines,
        )
