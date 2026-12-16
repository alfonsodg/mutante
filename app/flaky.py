"""Optional flaky-test recheck for killed mutants."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from .adapters.base import LanguageAdapter
from .config import env_bool
from .errors import CancelledError
from .execution import test_env as _test_env
from .sandbox import BaseSandbox


def check_flaky(
    repo_dir: Path,
    adapter: LanguageAdapter,
    sandbox: BaseSandbox,
    baseline_timeout: int,
    enriched: list[dict[str, Any]],
    cancel_event: threading.Event | None,
    warnings: list[str],
) -> dict[str, Any]:
    meta: dict[str, Any] = {"checked": False, "suspected": False, "rechecked": 0}
    if not env_bool("MUTANTE_FLAKY_CHECK", False) or adapter.name != "python":
        return meta
    killed = [m for m in enriched if m["status"] == "killed"]
    if not killed:
        return meta
    meta["checked"] = True
    for _mutant in killed[:2]:
        recheck = sandbox.run(
            adapter.test_command(repo_dir),
            repo_dir,
            baseline_timeout,
            _test_env(repo_dir),
            cancel_event,
        )
        meta["rechecked"] += 1
        if recheck.cancelled:
            raise CancelledError()
        if recheck.timed_out or recheck.code != 0:
            meta["suspected"] = True
            warnings.append(
                "Suspected flaky tests: the unmutated suite failed on "
                "re-check; results may be unstable."
            )
            break
    return meta
