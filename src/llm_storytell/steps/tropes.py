"""Trope- and phrase-removal step for the pipeline.

Runs after the critic for apps that ship ``context/banned_tropes.md`` and/or have
``banned_phrases`` in their merged config. Phrases are found by the code, so an app
without banned tropes only pays for an LLM call when a phrase is really there.
The LLM reviews the numbered paragraphs of ``final_script.md`` and returns
paragraph-level replacements; the code applies them, so untouched paragraphs are
guaranteed to survive verbatim. The edited script is then scanned again, until a
scan comes back clean or ``MAX_ROUNDS`` is reached.
"""

import json
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from llm_storytell.context import ContextLoaderError, build_prompt_context_vars
from llm_storytell.llm import LLMProvider, LLMProviderError, LLMResult
from llm_storytell.llm.token_tracking import record_token_usage
from llm_storytell.logging import RunLogger
from llm_storytell.pipeline.state import (
    StateIOError,
    load_state,
    update_state_atomic,
)
from llm_storytell.prompt_render import PromptRenderError, render_prompt
from llm_storytell.schemas import SchemaValidationError, validate_json_schema
from llm_storytell.steps.llm_io import save_llm_io
from llm_storytell.steps.response_utils import strip_code_fence

PROMPT_FILENAME = "40_tropes.md"
SCHEMA_FILENAME = "trope_edits.schema.json"

# Scan/edit rounds per run. The last round's edits are applied but not re-scanned.
MAX_ROUNDS = 3


class TropesStepError(Exception):
    """Raised when trope-removal step execution fails."""


class _InvalidEditsError(Exception):
    """The LLM response is not a usable edit list (retried once per round)."""


def split_paragraphs(text: str) -> list[str]:
    """Split a script into paragraphs on blank lines, dropping empty ones."""
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def apply_edits(paragraphs: list[str], edits: list[dict[str, Any]]) -> list[str]:
    """Return *paragraphs* with the given 1-based, inclusive ranges replaced.

    Raises:
        _InvalidEditsError: If a range is reversed, out of bounds or overlapping.
    """
    ordered = sorted(edits, key=lambda e: e["first_paragraph"])
    result: list[str] = []
    done = 0  # number of source paragraphs already consumed
    for edit in ordered:
        first, last = edit["first_paragraph"], edit["last_paragraph"]
        if last < first or last > len(paragraphs):
            raise _InvalidEditsError(
                f"invalid paragraph range {first}-{last} "
                f"(script has {len(paragraphs)} paragraphs)"
            )
        if first <= done:
            raise _InvalidEditsError(
                f"paragraph {first} is covered by more than one edit"
            )
        result.extend(paragraphs[done : first - 1])
        result.extend(split_paragraphs(edit["replacement"]))
        done = last
    result.extend(paragraphs[done:])
    if not result:
        raise _InvalidEditsError("edits would delete the whole script")
    return result


def find_phrases(paragraphs: list[str], phrases: list[str]) -> list[tuple[int, str]]:
    """Return (1-based paragraph number, phrase) for every banned phrase present.

    Matches whole words, ignoring case and line wrapping.
    """
    patterns = [
        (p, re.compile(rf"\b{r'\s+'.join(map(re.escape, p.split()))}\b", re.IGNORECASE))
        for p in phrases
    ]
    return [
        (i, phrase)
        for i, text in enumerate(paragraphs, 1)
        for phrase, pattern in patterns
        if pattern.search(text)
    ]


def _describe_hits(hits: list[tuple[int, str]]) -> str:
    return "; ".join(f'paragraph {i}: "{phrase}"' for i, phrase in hits)


def _parse_edits(
    content: str, schema_path: Path, logger: RunLogger
) -> list[dict[str, Any]]:
    try:
        data = json.loads(strip_code_fence(content))
    except json.JSONDecodeError as e:
        raise _InvalidEditsError(f"invalid JSON: {e}") from e
    try:
        validate_json_schema(data, schema_path, logger)
    except SchemaValidationError as e:
        raise _InvalidEditsError(str(e)) from e
    return data["edits"]


def _atomic_write(path: Path, text: str, logger: RunLogger) -> None:
    temp_file: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp"
        ) as f:
            temp_file = Path(f.name)
            f.write(text)
        temp_file.replace(path)
    except OSError as e:
        if temp_file is not None:
            temp_file.unlink(missing_ok=True)
        raise TropesStepError(f"Error writing {path.name}: {e}") from e
    logger.log_artifact_write(Path("artifacts") / path.name, path.stat().st_size)


def _call_llm(
    llm_provider: LLMProvider,
    prompt: str,
    stage_name: str,
    run_dir: Path,
    logger: RunLogger,
) -> LLMResult:
    """Call the LLM and persist prompt/response under llm_io/<stage_name>/."""

    def save(response: str | None, raw: Any | None, **meta: Any) -> None:
        try:
            save_llm_io(
                run_dir,
                stage_name,
                prompt,
                response,
                meta={**meta, "timestamp": datetime.now(timezone.utc).isoformat()},
                raw_response=raw,
            )
        except OSError as e:
            logger.warning(f"Failed to save LLM I/O for {stage_name}: {e}")

    provider = llm_provider.provider_name
    model = getattr(llm_provider, "_default_model", "unknown")
    save(None, None, status="pending", provider=provider, model=model)
    try:
        result = llm_provider.generate(
            prompt, step=stage_name, temperature=0.7, timeout=600
        )
    except LLMProviderError as e:
        save(None, None, status="error", provider=provider, model=model, error=str(e))
        raise TropesStepError(f"LLM provider error in {stage_name}: {e}") from e
    save(
        result.content,
        result.raw_response,
        status="success",
        provider=result.provider,
        model=result.model,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        total_tokens=result.total_tokens,
    )
    logger.info(f"{stage_name} LLM response: length={len(result.content)} chars")
    return result


def execute_tropes_step(
    run_dir: Path,
    context_dir: Path,
    prompts_dir: Path,
    llm_provider: LLMProvider,
    logger: RunLogger,
    schema_base: Path,
) -> None:
    """Replace banned tropes and phrases in ``artifacts/final_script.md``.

    Writes the edited ``final_script.md``, the critic's version as
    ``final_script_pre_tropes.md``, and ``trope_report.json``. Artifacts and
    ``state.json`` are only written once every round has succeeded.

    Raises:
        TropesStepError: If inputs are missing, the LLM call fails, or the LLM
            returns an unusable edit list twice in one round.
    """
    artifacts_dir = run_dir / "artifacts"
    script_path = artifacts_dir / "final_script.md"
    try:
        state = load_state(run_dir)
        original = script_path.read_text(encoding="utf-8")
        context_vars = build_prompt_context_vars(context_dir, state)
    except (StateIOError, ContextLoaderError) as e:
        raise TropesStepError(str(e)) from e
    except OSError as e:
        raise TropesStepError(
            f"Cannot read {script_path}: {e}. "
            "Pipeline step 'critic' must be completed first."
        ) from e
    has_tropes = bool(context_vars["banned_tropes"].strip())
    phrases = state.get("selected_context", {}).get("banned_phrases") or []
    if not has_tropes and not phrases:
        raise TropesStepError(
            f"Nothing is banned: {context_dir / 'banned_tropes.md'} is missing or "
            "empty and no banned_phrases are configured"
        )

    paragraphs = split_paragraphs(original)
    rounds: list[dict[str, Any]] = []
    usage: list[dict[str, Any]] = []
    clean = False

    for round_no in range(1, MAX_ROUNDS + 1):
        hits = find_phrases(paragraphs, phrases)
        if not has_tropes and not hits:
            clean = True
            break
        try:
            prompt = render_prompt(
                prompts_dir / PROMPT_FILENAME,
                {
                    **context_vars,
                    "seed": state.get("seed", ""),
                    "language": state.get("language", "en"),
                    "banned_tropes": context_vars["banned_tropes"].strip() or "None.",
                    "phrase_hits": _describe_hits(hits) or "None.",
                    "numbered_script": "\n\n".join(
                        f"[{i}] {p}" for i, p in enumerate(paragraphs, 1)
                    ),
                },
            )
        except PromptRenderError as e:
            raise TropesStepError(f"Cannot render {PROMPT_FILENAME}: {e}") from e

        edits: list[dict[str, Any]] = []
        for attempt in range(2):
            stage_name = f"tropes_{round_no:02d}" + ("_retry" if attempt else "")
            result = _call_llm(llm_provider, prompt, stage_name, run_dir, logger)
            usage.append(
                record_token_usage(
                    logger=logger,
                    step=stage_name,
                    provider=result.provider,
                    model=result.model,
                    prompt_tokens=result.prompt_tokens or 0,
                    completion_tokens=result.completion_tokens or 0,
                    total_tokens=result.total_tokens,
                    cache_read_tokens=result.cache_read_tokens or 0,
                    cache_write_tokens=result.cache_write_tokens or 0,
                )
            )
            try:
                edits = _parse_edits(
                    result.content, schema_base / SCHEMA_FILENAME, logger
                )
                edited = apply_edits(paragraphs, edits)
                left = find_phrases(edited, phrases)
                if left and not attempt:
                    raise _InvalidEditsError(
                        "after your edits, banned phrases remain in "
                        + ", ".join(sorted({f'"{phrase}"' for _, phrase in left}))
                    )
                break
            except _InvalidEditsError as e:
                if attempt:
                    raise TropesStepError(
                        f"{stage_name} returned an unusable edit list: {e}"
                    ) from e
                logger.warning(f"{stage_name}: unusable edit list ({e}); retrying once")
                prompt += (
                    f"\n\n## Correction\nA previous answer was rejected: {e}. "
                    "Return the complete, corrected JSON object."
                )

        logger.info(f"Trope round {round_no}: {len(edits)} edit(s)")
        if not edits:
            clean = not left
            break
        rounds.append(
            {
                "round": round_no,
                "edits": [
                    {
                        "trope": e["trope"],
                        "original": "\n\n".join(
                            paragraphs[e["first_paragraph"] - 1 : e["last_paragraph"]]
                        ),
                        "replacement": e["replacement"],
                    }
                    for e in edits
                ],
            }
        )
        paragraphs = edited

    if not clean:
        logger.warning(
            f"Trope step stopped without a clean scan after round {round_no}; the last "
            "edits were applied but not re-scanned. See artifacts/trope_report.json."
        )

    if rounds:
        _atomic_write(artifacts_dir / "final_script_pre_tropes.md", original, logger)
        _atomic_write(script_path, "\n\n".join(paragraphs), logger)
    report = {"last_scan_clean": clean, "rounds": rounds}
    _atomic_write(
        artifacts_dir / "trope_report.json",
        json.dumps(report, indent=2, ensure_ascii=False),
        logger,
    )

    def updater(s: dict[str, Any]) -> None:
        s["trope_report_path"] = "artifacts/trope_report.json"
        s["token_usage"].extend(usage)

    try:
        update_state_atomic(run_dir, updater)
    except StateIOError as e:
        raise TropesStepError(str(e)) from e
