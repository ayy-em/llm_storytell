"""Tests for the trope-removal step and its context/runner wiring."""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from llm_storytell.cli import main
from llm_storytell.context import ContextLoader, build_prompt_context_vars
from llm_storytell.llm import LLMProvider, LLMProviderError, LLMResult
from llm_storytell.logging import RunLogger
from llm_storytell.steps.tropes import (
    MAX_ROUNDS,
    TropesStepError,
    apply_edits,
    execute_tropes_step,
    find_phrases,
    split_paragraphs,
)
from test_e2e import MockLLMProvider, temp_app_structure  # noqa: F401

ROOT = Path(__file__).parent.parent
PROMPTS = ROOT / "prompts" / "app-defaults"
SCHEMAS = ROOT / "src" / "llm_storytell" / "schemas"
SCRIPT = "Day one.\n\nThree knocks at the door.\n\nWe ran."


def _edit(first: int, last: int, replacement: str) -> dict[str, Any]:
    return {
        "first_paragraph": first,
        "last_paragraph": last,
        "trope": "three knocks",
        "replacement": replacement,
    }


def _response(*edits: dict[str, Any]) -> str:
    return json.dumps({"edits": list(edits)})


class ScriptedProvider(LLMProvider):
    """Returns queued responses in order; an exception in the queue is raised."""

    def __init__(self, *responses: str | Exception) -> None:
        super().__init__(provider_name="mock")
        self.responses = list(responses)
        self.steps: list[str] = []
        self.prompts: list[str] = []

    def generate(
        self, prompt: str, *, step: str, model: str | None = None, **kwargs: Any
    ) -> LLMResult:
        self.steps.append(step)
        self.prompts.append(prompt)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return LLMResult(
            content=response,
            provider="mock",
            model="mock-model",
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
        )


@pytest.fixture
def run_dir(tmp_path: Path) -> Path:
    run = tmp_path / "run"
    (run / "artifacts").mkdir(parents=True)
    (run / "artifacts" / "final_script.md").write_text(SCRIPT, encoding="utf-8")
    state = {
        "seed": "A seed.",
        "language": "en",
        "selected_context": {
            "location": None,
            "characters": ["a.md"],
            "world_files": [],
        },
        "token_usage": [],
    }
    (run / "state.json").write_text(json.dumps(state), encoding="utf-8")
    return run


@pytest.fixture
def context_dir(tmp_path: Path) -> Path:
    context = tmp_path / "context"
    (context / "characters").mkdir(parents=True)
    (context / "lore_bible.md").write_text("Lore.", encoding="utf-8")
    (context / "characters" / "a.md").write_text("Ann.", encoding="utf-8")
    (context / "banned_tropes.md").write_text("- NO-KNOCKING", encoding="utf-8")
    return context


def _run(run_dir: Path, context_dir: Path, provider: LLMProvider) -> None:
    execute_tropes_step(
        run_dir=run_dir,
        context_dir=context_dir,
        prompts_dir=PROMPTS,
        llm_provider=provider,
        logger=RunLogger(run_dir / "run.log"),
        schema_base=SCHEMAS,
    )


def _script(run_dir: Path) -> str:
    return (run_dir / "artifacts" / "final_script.md").read_text(encoding="utf-8")


def _json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_apply_edits_replaces_ranges_and_keeps_the_rest() -> None:
    paragraphs = split_paragraphs("a\n\nb\n\n\nc\n \nd\n\ne")
    assert paragraphs == ["a", "b", "c", "d", "e"]
    edits = [_edit(5, 5, ""), _edit(2, 3, "X\n\nY")]  # unordered on purpose
    assert apply_edits(paragraphs, edits) == ["a", "X", "Y", "d"]


def test_edits_are_applied_then_rescanned_until_clean(
    run_dir: Path, context_dir: Path
) -> None:
    provider = ScriptedProvider(
        _response(_edit(2, 2, "The door came off its hinges.")), _response()
    )
    _run(run_dir, context_dir, provider)

    assert provider.steps == ["tropes_01", "tropes_02"]
    assert "- NO-KNOCKING" in provider.prompts[0]
    assert "[2] Three knocks at the door." in provider.prompts[0]
    assert "[2] The door came off its hinges." in provider.prompts[1]
    assert _script(run_dir) == "Day one.\n\nThe door came off its hinges.\n\nWe ran."

    artifacts = run_dir / "artifacts"
    assert (artifacts / "final_script_pre_tropes.md").read_text() == SCRIPT
    report = _json(artifacts / "trope_report.json")
    assert report["last_scan_clean"] is True
    assert report["rounds"][0]["edits"][0]["original"] == "Three knocks at the door."
    state = _json(run_dir / "state.json")
    assert [u["step"] for u in state["token_usage"]] == ["tropes_01", "tropes_02"]
    assert state["trope_report_path"] == "artifacts/trope_report.json"
    assert (run_dir / "llm_io" / "tropes_01" / "response.txt").exists()


def test_clean_script_is_left_untouched(run_dir: Path, context_dir: Path) -> None:
    _run(run_dir, context_dir, ScriptedProvider(_response()))
    assert _script(run_dir) == SCRIPT
    assert not (run_dir / "artifacts" / "final_script_pre_tropes.md").exists()
    report = _json(run_dir / "artifacts" / "trope_report.json")
    assert report == {"last_scan_clean": True, "rounds": []}


def test_stops_after_max_rounds_and_reports_unverified(
    run_dir: Path, context_dir: Path
) -> None:
    provider = ScriptedProvider(
        *[_response(_edit(2, 2, f"Version {i}.")) for i in range(MAX_ROUNDS)]
    )
    _run(run_dir, context_dir, provider)
    assert f"Version {MAX_ROUNDS - 1}." in _script(run_dir)
    report = _json(run_dir / "artifacts" / "trope_report.json")
    assert report["last_scan_clean"] is False
    assert len(report["rounds"]) == MAX_ROUNDS
    assert "not re-scanned" in (run_dir / "run.log").read_text()


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        ("not json", "invalid JSON"),
        ('{"edits": [{"first_paragraph": 1}]}', "Schema validation failed"),
        (_response(_edit(2, 9, "x")), "invalid paragraph range 2-9"),
        (_response(_edit(3, 2, "x")), "invalid paragraph range 3-2"),
        (_response(_edit(1, 2, "x"), _edit(2, 3, "y")), "more than one edit"),
        (_response(_edit(1, 3, "")), "delete the whole script"),
    ],
)
def test_unusable_edit_list_is_retried_once_then_fails(
    run_dir: Path, context_dir: Path, bad: str, reason: str
) -> None:
    provider = ScriptedProvider(bad, bad)
    state_before = (run_dir / "state.json").read_text()
    with pytest.raises(TropesStepError, match=reason):
        _run(run_dir, context_dir, provider)
    assert provider.steps == ["tropes_01", "tropes_01_retry"]
    assert reason in provider.prompts[1]
    assert _script(run_dir) == SCRIPT
    assert (run_dir / "state.json").read_text() == state_before


def test_retry_can_recover(run_dir: Path, context_dir: Path) -> None:
    provider = ScriptedProvider("oops", _response(_edit(2, 2, "Fixed.")), _response())
    _run(run_dir, context_dir, provider)
    assert "Fixed." in _script(run_dir)


def test_provider_error_fails_the_step(run_dir: Path, context_dir: Path) -> None:
    with pytest.raises(TropesStepError, match="tropes_01: boom"):
        _run(run_dir, context_dir, ScriptedProvider(LLMProviderError("boom")))
    assert _script(run_dir) == SCRIPT


def test_missing_trope_list_fails(run_dir: Path, context_dir: Path) -> None:
    (context_dir / "banned_tropes.md").unlink()
    with pytest.raises(TropesStepError, match="Nothing is banned"):
        _run(run_dir, context_dir, ScriptedProvider())


def test_banned_tropes_are_loaded_and_folded_into_style_rules(
    context_dir: Path,
) -> None:
    selection = ContextLoader(context_dir).load_context("run-x")
    assert selection.always_loaded["banned_tropes.md"] == "- NO-KNOCKING"
    state = {"selected_context": {"characters": ["a.md"]}}
    context_vars = build_prompt_context_vars(context_dir, state)
    assert "- NO-KNOCKING" in context_vars["style_rules"]

    (context_dir / "banned_tropes.md").unlink()
    context_vars = build_prompt_context_vars(context_dir, state)
    assert context_vars["banned_tropes"] == "" == context_vars["style_rules"]


# --- Banned phrases -------------------------------------------------------------


@pytest.fixture
def phrase_run(run_dir: Path, context_dir: Path) -> Path:
    """A run whose app bans a phrase but no tropes, with the phrase in the script."""
    (context_dir / "banned_tropes.md").unlink()
    state = _json(run_dir / "state.json")
    state["selected_context"]["banned_phrases"] = ["came out flat"]
    (run_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
    script = "Day one.\n\nHis voice Came out\nflat.\n\nWe ran."
    (run_dir / "artifacts" / "final_script.md").write_text(script, encoding="utf-8")
    return run_dir


def test_find_phrases_ignores_case_and_wrapping_but_needs_whole_words() -> None:
    paragraphs = ["It came  out\nFLAT.", "It came out flatter.", "Fine."]
    assert find_phrases(paragraphs, ["came out flat"]) == [(1, "came out flat")]


def test_banned_phrase_is_reworded(phrase_run: Path, context_dir: Path) -> None:
    provider = ScriptedProvider(_response(_edit(2, 2, "He mumbled.")))
    _run(phrase_run, context_dir, provider)
    assert provider.steps == ["tropes_01"]  # verified by code, no second scan
    assert 'paragraph 2: "came out flat"' in provider.prompts[0]
    assert _script(phrase_run) == "Day one.\n\nHe mumbled.\n\nWe ran."
    report = _json(phrase_run / "artifacts" / "trope_report.json")
    assert report["last_scan_clean"] is True


def test_no_llm_call_when_no_phrase_is_present(
    phrase_run: Path, context_dir: Path
) -> None:
    (phrase_run / "artifacts" / "final_script.md").write_text("Fine.")
    _run(phrase_run, context_dir, ScriptedProvider())
    assert _script(phrase_run) == "Fine."


def test_ignored_phrase_is_retried_then_reported(
    phrase_run: Path, context_dir: Path
) -> None:
    provider = ScriptedProvider(_response(), _response())
    _run(phrase_run, context_dir, provider)
    assert provider.steps == ["tropes_01", "tropes_01_retry"]
    assert "banned phrases remain" in provider.prompts[1]
    report = _json(phrase_run / "artifacts" / "trope_report.json")
    assert report["last_scan_clean"] is False
    assert "without a clean scan" in (phrase_run / "run.log").read_text()


def test_banned_phrases_are_folded_into_style_rules(context_dir: Path) -> None:
    state = {
        "selected_context": {"characters": ["a.md"], "banned_phrases": ["came out x"]}
    }
    assert (
        '- "came out x"' in build_prompt_context_vars(context_dir, state)["style_rules"]
    )


# --- Pipeline wiring ----------------------------------------------------------


class _PipelineProvider(MockLLMProvider):
    def generate(self, prompt: str, *, step: str, **kwargs: Any) -> LLMResult:  # type: ignore[override]
        result = super().generate(prompt, step=step, **kwargs)
        if not step.startswith("tropes_"):
            return result
        edits = [_edit(2, 2, "Replaced.")] if step == "tropes_01" else []
        return LLMResult(content=_response(*edits), provider="mock", model="mock-model")


def _run_cli(
    base: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, _PipelineProvider]:
    provider = _PipelineProvider()
    monkeypatch.chdir(base)
    monkeypatch.setattr(
        "llm_storytell.pipeline.runner.create_llm_provider", lambda *a, **k: provider
    )
    args = ["run", "--app", "test-app", "--seed", "A seed.", "--beats", "2"]
    return main([*args, "--run-id", "r1", "--no-tts"]), provider


def test_pipeline_runs_tropes_step_only_when_app_bans_tropes(
    temp_app_structure: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code, provider = _run_cli(temp_app_structure, monkeypatch)
    assert code == 0
    assert not any(c["step"].startswith("tropes") for c in provider.calls)
    shutil.rmtree(temp_app_structure / "runs")

    context = temp_app_structure / "apps" / "test-app" / "context"
    (context / "banned_tropes.md").write_text("- NO-KNOCKING", encoding="utf-8")
    code, provider = _run_cli(temp_app_structure, monkeypatch)
    assert code == 0
    assert [c["step"] for c in provider.calls][-3:] == [
        "critic",
        "tropes_01",
        "tropes_02",
    ]
    outline_prompt = provider.calls[0]["prompt"]
    assert "- NO-KNOCKING" in outline_prompt
    assert "Replaced." in _script(temp_app_structure / "runs" / "r1")


def test_pipeline_applies_default_banned_phrases_to_every_app(
    temp_app_structure: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shutil.copy(ROOT / "apps" / "default_config.yaml", temp_app_structure / "apps")
    code, provider = _run_cli(temp_app_structure, monkeypatch)
    assert code == 0
    assert '- "came out flat"' in provider.calls[0]["prompt"]
    assert provider.calls[-1]["step"] == "critic"  # phrase absent: no extra call


def test_pipeline_fails_before_any_llm_call_when_template_missing(
    temp_app_structure: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = temp_app_structure / "apps" / "test-app" / "context"
    (context / "banned_tropes.md").write_text("- NO-KNOCKING", encoding="utf-8")
    (temp_app_structure / "prompts" / "app-defaults" / "40_tropes.md").unlink()
    code, provider = _run_cli(temp_app_structure, monkeypatch)
    assert code == 1
    assert provider.calls == []
    log = (temp_app_structure / "runs" / "r1" / "run.log").read_text()
    assert "40_tropes.md" in log
