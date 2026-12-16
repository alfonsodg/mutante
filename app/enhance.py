"""LLM survivor enhancement with iterated verified killing tests."""

from pathlib import Path
from typing import Any

from . import llm, test_synth
from .adapters.base import LanguageAdapter
from .config import env_int
from .sandbox import BaseSandbox


def enhance_survivors(
    repo_dir: Path,
    enriched: list[dict[str, Any]],
    raw_by_id: dict[str, dict[str, Any]],
    client: llm.LLMClient,
    adapter: LanguageAdapter,
    sandbox: BaseSandbox,
    scratch_root: Path,
    synth_enabled: bool,
    warnings: list[str],
) -> None:
    max_enhance = env_int("MUTANTE_LLM_MAX_SURVIVORS", 3, 0, 20)
    enhanced_count = 0
    for clean in enriched:
        if clean["status"] != "survived" or enhanced_count >= max_enhance:
            continue
        try:
            enhanced = llm.enhance_survivor(clean, client, language=adapter.name)
        except llm.LLMError as exc:
            warnings.append(f"LLM explanation skipped: {exc}")
            break
        clean.update(enhanced)
        enhanced_count += 1
        if (
            adapter.name in {"python", "javascript"}
            and synth_enabled
            and enhanced.get("suggested_test")
        ):
            _verify_with_refinement(
                repo_dir,
                clean,
                raw_by_id[clean["id"]],
                client,
                sandbox,
                scratch_root,
                warnings,
                language=adapter.name,
            )


def _verify_with_refinement(
    repo_dir: Path,
    clean: dict[str, Any],
    raw_mutant: dict[str, Any],
    client: llm.LLMClient,
    sandbox: BaseSandbox,
    scratch_root: Path,
    warnings: list[str],
    language: str = "python",
) -> None:
    attempts = 0
    max_attempts = env_int("MUTANTE_LLM_TEST_ATTEMPTS", 3, 1, 5)
    synth_timeout = env_int("MUTANTE_SYNTH_TIMEOUT", 5, 1, 30)
    test_code = clean["suggested_test"]
    verification: dict[str, Any] = {}
    while attempts < max_attempts:
        attempts += 1
        try:
            verification = test_synth.verify_test_candidate(
                repo_dir,
                raw_mutant,
                test_code,
                sandbox,
                scratch_root,
                timeout=synth_timeout,
                test_name_hint=f"llm_{clean['id'].lower()}_{attempts}",
            )
        except Exception as exc:  # noqa: BLE001
            verification = {
                "passed_on_original": False,
                "failed_on_mutant": False,
                "attempts": attempts,
                "reason": f"verification error: {type(exc).__name__}",
                "output_tail": "",
            }
        if verification.get("passed_on_original") and verification.get("failed_on_mutant"):
            verification["reason"] = "verified"
            break
        if attempts >= max_attempts:
            break
        try:
            refined = llm.refine_killing_test(
                clean, test_code, verification, client, language=language
            )
        except llm.LLMError as exc:
            warnings.append(f"LLM test refinement skipped: {exc}")
            break
        test_code = refined["suggested_test"]
        if refined.get("explanation"):
            clean["explanation"] = refined["explanation"]
    verification["attempts"] = attempts
    clean["suggested_test"] = test_code
    clean["test_verified"] = bool(
        verification.get("passed_on_original") and verification.get("failed_on_mutant")
    )
    clean["test_verification"] = verification
    clean["llm_enhanced"] = True
