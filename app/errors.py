"""Shared exception types."""

from __future__ import annotations


class AnalysisError(Exception):
    def __init__(self, message: str, output: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.output = output


class CancelledError(Exception):
    """Raised when a running analysis job is cancelled."""

    def __init__(self, message: str = "Job cancelled.") -> None:
        super().__init__(message)
        self.message = message
