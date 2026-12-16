"""Language adapter protocol and auto-detection."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..errors import AnalysisError


class LanguageAdapter:
    name = "base"
    display_name = "base"

    def detect(self, repo: Path) -> bool:
        raise NotImplementedError

    def test_command(self, repo: Path) -> list[str]:
        raise NotImplementedError

    def generate_mutants(
        self,
        repo: Path,
        max_mutants: int = 20,
        operators: set[str] | None = None,
        covered_lines: dict[str, set[int]] | None = None,
        stats: dict[str, int] | None = None,
        changed_lines: dict[str, set[int]] | None = None,
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def test_files(self, repo: Path) -> list[Path]:
        raise NotImplementedError


def get_adapter(repo: Path) -> LanguageAdapter:
    from .javascript_adapter import JavaScriptAdapter  # noqa: PLC0415
    from .python_adapter import PythonAdapter  # noqa: PLC0415

    adapters: list[LanguageAdapter] = [PythonAdapter(), JavaScriptAdapter()]
    for adapter in adapters:
        if adapter.detect(repo):
            return adapter
    raise AnalysisError(
        "No supported test suite detected. Supported: Python with pytest, "
        "JavaScript/TypeScript with node --test, Jest or Vitest."
    )
