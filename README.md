# LLM-Storytell

## General info

This README’s primary target audience is **AI agents working on this repository**.
It is also accurate for humans who enjoy clarity.

![LLM-Storytell - Title image](assets/hero-image.png)


The system is pipeline-first and app-configured: a single core pipeline operates over different “apps” (content profiles) that define tone, context, structure, and output expectations.

It is designed to support **multiple content “apps”** (profiles), each with its own:

* Lore and world context
* Tone and narration rules
* Output length and structure
* Audio / voice / background style (v1.1+)

The committed example app is **example_app**; run with `--app example_app` to try the pipeline. It will not be the last.

---

## Design goals

The README intentionally avoids low-level mechanics; **`SPEC.md` is the source of truth** for execution details.

The system is explicitly designed to:

* Generate long-form content from short prompts
* Be **reproducible and inspectable**
* Be able to work with both extremely limited and over-supplied broader context
* Avoid hidden memory or conversational drift
* Persist *everything* to disk
* Be extended by configuration and content files, not code changes
* Be safe to operate via automated coding agents

Creativity is allowed. Ambiguity is not.

---

## Cursor IDE note (important)

This repository includes a `.cursor/` directory containing **project-level agent rules**.

If you are using Cursor:

* Do **not** delete or modify `.cursor/rules/`
* If human, read `CURSOR_WORKFLOW.md`
* These rules define the required task workflow, validation steps, and scope limits

If you are not using Cursor:

* Treat these rules as authoritative documentation of the intended agent workflow

---

## What this project is (and is not)

### This **is**

* A general-purpose **content generation pipeline**
* A deterministic orchestration of LLM calls
* A system for producing text, audio, and later video
* A framework for multiple content profiles (“apps”)

### This **is not**

* A chat interface
* An interactive storytelling engine
* A real-time or streaming generator
* A hosted service (yet)
* A creative writing assistant

This is infrastructure. Not vibes.

---

## Core concept: apps / profiles

An **app** defines *what kind of content* is being generated.

Each app provides:

* A lore bible
* Context snippets (locations, characters, etc.)
* Tone and narration rules
* Expected output length
* Audio and presentation defaults (future versions)

Apps may range from minimal configurations (e.g. a single lore file and a short prompt producing a one-page story) to extensive setups with large rotating context libraries and long-form outputs.

Example apps:

* `example_app` — minimal committed app under `apps/example_app/`; run with `--app example_app` to try the pipeline.
* `grim-narrator` - 60-minute bleak, depressive, slow-paced stories about a dystopian future
* `toddler-bedtime` - 10-minute lighthearted stories about cars, upbeat tone, calm voice
* ... more to follow!

### MVP scope

* **example_app** (committed) exists; other apps are gitignored under `apps/`.
* Architecture assumes more will be added

---

## Context handling (MVP behavior)

For the active app (e.g. `example_app`), context lives under `apps/<app_name>/context/`:

* **Required:** The app’s **lore bible** (`apps/<app_name>/context/lore_bible.md`) must exist, and at least one character file in `apps/<app_name>/context/characters/*.md` must exist. If either is missing, the run fails early with a clear error.
* **Optional:** If `apps/<app_name>/context/locations/` has `.md` files, exactly one location is included (chosen at random per run). If `apps/<app_name>/context/world/` has `.md` files, all are loaded in alphabetical order and folded into the lore bible with a visible separator; the list is stored in `selected_context.world_files`.
* **Location and characters** are selected at random each run: one location (when present) and up to N character files (N from app config or pipeline default; `max_characters=0` means all). Selection is seeded by `run_id`, so the same run_id reproduces the same selection. Selections are logged and persisted in `state.json`.
* **Banned tropes (optional):** `apps/<app_name>/context/banned_tropes.md` lists story clichés the app must avoid. It is appended to the style rules for every writing step, and it enables a trope-removal step after the critic that rewrites only the offending paragraphs of the final script. See `artifacts/trope_report.json` for what was changed. Costs roughly one to three extra LLM calls per run.
* **Banned phrases:** `banned_phrases` in `apps/default_config.yaml` lists exact phrases no story in any app may contain. An app can add its own under the same key in `app_config.yaml` (added to the defaults, not replacing them). The final script is searched for them, and an extra LLM call is made only when one is found.

---

## How it works (intentionally high-level)

1. A short seed prompt is provided via CLI
2. The active app’s rules and context are loaded
3. A fixed multi-stage pipeline runs:
   * outline → (for each beat: section then summarize) → critic → trope/phrase removal (see Banned tropes and Banned phrases above)
4. All intermediate artifacts are persisted
5. A final script is produced
6. Later versions convert this into audio and video

Detailed mechanics live in `SPEC.md`.
README stays readable.

### LLM provider abstraction (v1.0)

All LLM calls go through a small provider interface (`LLMProvider`) instead of using vendor SDKs directly. The default implementation is an OpenAI-backed provider that returns an `LLMResult` object containing:

- Provider and model identifiers
- Prompt / completion / total token counts (when the backend reports them)

Pipeline steps are responsible for taking this metadata and recording token usage into `run.log` and `state.json` via the logging and token-tracking utilities.

**Prompt caching:** the default outline, section, critic and tropes templates share an identical "Story context" prefix (seed, language, lore, style, location, characters) ending in a `<!-- cache-break -->` marker. Claude gets an explicit cache breakpoint there and OpenAI caches the prefix automatically, so in a typical run most context tokens after the first call are billed at the cached rate. The run summary shows `N input (M from cache)`. See `SPEC.md` → Prompt caching.

### Prompt Templates and Variable Contracts

Each pipeline step uses a prompt template from `apps/<app_name>/prompts/` if that directory exists, otherwise from `prompts/app-defaults/`. Templates are `.md` files and use Python string formatting with variables provided by the pipeline code.

**Important constraints:**

* **Strict variable validation**: All variables referenced in prompt templates must be provided by the corresponding step code. Missing variables cause immediate failures (no silent fallbacks).
* **Code is authoritative**: Prompt templates must match the variables provided by pipeline steps, not vice versa.
* **Variable contracts**: Each step has a documented contract of required vs optional variables (see `SPEC.md` for details).
* **Fail-fast behavior**: The `prompt_render.py` module validates all variables before rendering, ensuring prompt-code consistency is caught at runtime.

**Known limitations:**

* `00_seed.md` exists but is currently unused (reserved for future seed normalization step).
* Style inputs use `style_rules` (combined from `style/*.md` files), not separate `style_narration`/`style_tone` variables.
* Context variables (`location_context`, `character_context`) may be empty strings if no context files are selected.
* Optional variables are always provided but may be empty strings.

For detailed per-step variable contracts, see `SPEC.md` section "Prompt Variable Contracts".

---

## Repository structure (simplified)

```
LLM-Storytell/
  pyproject.toml
  README.md
  SPEC.md
  CONTRIBUTING.md
  TASKS.md
  COMPLETED_TASKS.md

  config/
    pipeline.yaml
    model.yaml
    creds.json (gitignored)

  apps/
    default_config.yaml
    <app_name>/
      context/
        lore_bible.md
        characters/
        locations/
        world/
        style/
        banned_tropes.md  (optional; enables the trope-removal step)
      prompts/         (optional; if absent, app uses app-defaults)
      app_config.yaml   (optional)
      assets/           (optional: album-cover.png, bg-music.* for TTS runs)

  assets/               (optional: default-bg-music.wav, album-cover.png for TTS runs)

  prompts/
    README.md
    shared/
    app-defaults/

  runs/
    <run_id>/
      run.log
      inputs.json
      state.json
      artifacts/
      llm_io/
      tts/           (when TTS enabled: prompts/, outputs/)
      voiceover/     (when TTS enabled: stitched and polished voiceover, bg)

  src/
    llm_storytell/
      pipeline/
      steps/
      schemas/
  
  tests/
    fixtures/
```

App-specific structure may evolve. Generated content must never be committed.

---

## Quickstart

### Prerequisites

* Python **3.12**
* `uv`
* OpenAI API key for the default text LLM and for TTS when using OpenAI TTS
* Anthropic API key only if you use **`--llm-provider claude`** (or set `llm_provider: claude` in app / default config)
* **ffmpeg** (required when TTS/audio is enabled): used for stitching TTS segments, polishing the voiceover (clean/reverb/de-ess/limit), and mixing with background music. Must be on PATH.
* **Pango** (for the `--no-tts` PDF copy in `runs/book/`, via WeasyPrint). On macOS: `brew install pango`; with uv-managed Python also `export DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib`, otherwise the PDF step logs `Book copy failed: cannot load library 'libgobject-2.0-0'` and is skipped.

### Setup

```bash
git clone https://github.com/ayy-em/llm_storytell.git
cd llm_storytell
uv sync
```

Credentials are read from a file; no environment variables are required. Create `config/creds.json`:

```json
{
  "OPENAI_KEY": "your_openai_key_here",
  "ANTHROPIC_API_KEY": "optional: required when using Claude for text (--llm-provider claude or llm_provider in YAML)",
  "TELEGRAM_BOT_API_TOKEN": "optional: bot token for --delivery",
  "TELEGRAM_RECEIVER_ID": "optional: numeric chat id or @username for --delivery"
}
```

For Claude text runs you may use **`ANTHROPIC_API_KEY`** or **`anthropic_api_key`** in `config/creds.json` (same file as OpenAI). OpenAI keys are accepted under the existing field names (`OPENAI_KEY`, `openai_api_key`, etc.).

For **`--delivery`**, both `TELEGRAM_BOT_API_TOKEN` and `TELEGRAM_RECEIVER_ID` must be set in `config/creds.json`. The pipeline sends the deliverable this run wrote under `runs/book/` (the book-copy step); if that copy failed, delivery fails rather than sending an older file. See `docs/telegram-delivery.md` for details.

**Minimal .gitignore:** The repo ignores `runs/`, `apps/` (except `apps/example_app/`), and `config/creds.json`. App data lives under `apps/<app_name>/`; only `apps/example_app/` is committed as an example.

---

## Running the pipeline

From the project root (with venv active or via `uv run`):

```bash
uv run python -m llm_storytell run \
  --app example_app \
  --seed "A low-level worker describes a single ordinary day in a decaying future city."
```

On success, a new directory `runs/<run_id>/` is created containing:

* `run.log` — timestamped run and stage log
* `inputs.json` — run inputs (app, seed, beats, language, `llm_provider`, model, paths)
* `state.json` — pipeline state (app, seed, language, outline, sections, summaries, token usage; when TTS enabled: `tts_config`, and after TTS step: `tts_token_usage`)
* `artifacts/` — `10_outline.json`, `20_section_01.md` … `20_section_NN.md`, `final_script.md`, `editor_report.json`; when the app bans tropes or phrases: `trope_report.json` and, if anything was changed, `final_script_pre_tropes.md` (the critic's version); when TTS/audio runs: `story-<app4>-<llm_model>-<tts_model>-<tts_voice>-<DD-MM>.<ext>` (final narrated audio; `<app4>` is the first four characters of the sanitized app name; `<DD-MM>` is the pipeline’s current calendar day in Europe/Berlin, CET/CEST)
* `llm_io/` — per-stage prompt/response debug files

When TTS is enabled (default), the pipeline also runs a TTS step and an audio-prep step after the critic. The audio-prep step stitches TTS segments, applies a single-pass voiceover polish (highpass/lowpass, EQ, normalization, light reverb, de-ess, limiter), then mixes with background music. In that case the run directory additionally contains:

* `tts/` — `prompts/` (chunked text per segment), `outputs/` (audio segments)
* `voiceover/` — stitched and polished voiceover track and intermediate bg-music files
* `artifacts/story-<app4>-<llm_model>-<tts_model>-<tts_voice>-<DD-MM>.<ext>` — final narration (voice + background music); date suffix is the current day in Europe/Berlin when the file is written. ID3 `title` is the current Europe/Berlin calendar day as **`DD.MM - `** followed by the run seed (from `inputs.json`), truncated to 30 characters, unless `audio_title` is set in app config (the date prefix is always applied). If `apps/<app_name>/assets/album-cover.png` or repo-root `assets/album-cover.png` exists, that image is embedded as album cover in the final MP3/M4A. A copy is also written under `runs/book/` as `<DD-MM>_<app4>_<model>_<tts_voice>.mp3` (same CET date); if that name already exists, `_<N>` is inserted before the extension (`_2`, `_3`, …).

On completion, the CLI and `run.log` show combined Chat token and TTS character usage and an estimated cost (Chat + TTS). Runs are immutable once completed.

---

## Supported CLI arguments

| Flag | Values allowed | Description |
|------|----------------|-------------|
| `--app` | app name (required) | App to run. Must exist under `apps/` (i.e. `apps/<app_name>/` with at least `context/lore_bible.md`). |
| `--seed` | string (required) | Short story description (2–3 sentences). |
| `--beats` | integer 1–20 | Number of outline beats. Default: from app config (or pipeline default). |
| `--sections` | integer 1–20 | Alias for `--beats` (use one or the other). |
| `--run-id` | string | Override run ID. Default: `run-YYYYMMDD-HHMMSS`. |
| `--config-path` | path | Config directory. Default: `config/`. |
| `--model` | model identifier | Model for all **text** LLM calls (outline through critic). Default from merged app config; with Claude, an OpenAI-style default model id may be replaced by `claude-sonnet-5-6` unless you set `--model` or a Claude model in YAML. |
| `--llm-provider` | `openai` or `claude` | Text LLM backend. Resolution: CLI → `app_config.yaml` → `default_config.yaml`. Claude requires `ANTHROPIC_API_KEY` (or `anthropic_api_key`) in `config/creds.json`. |
| `--section-length` | integer N | Target words per section; pipeline uses range `[N*0.8, N*1.2]`. Overrides app config when set. |
| `--word-count` | integer N (100 < N < 15000) | Target total word count. Pipeline derives beat count and section length; see SPEC. |
| `--tts` | flag | Enable TTS after critic (default). Pipeline runs TTS step then audio-prep; produces `tts/`, `voiceover/`, and `artifacts/story-<app4>-<llm_model>-<tts_model>-<tts_voice>-<DD-MM>.<ext>`. Requires ffmpeg on PATH. |
| `--no-tts` | flag | Disable TTS; pipeline ends after critic step. No `tts_config` in state. |
| `--tts-provider` | string | TTS provider (e.g. openai). Overrides app config. Resolution: CLI → app_config → default. |
| `--tts-voice` | string | TTS voice (e.g. Onyx). Overrides app config. Resolution: CLI → app_config → default. |
| `--language` | ISO 639-1 code (e.g. `en`, `es`) | Language for story output. Overrides app config. Resolution: CLI → `app_config.yaml` → `default_config.yaml` (default `en`). Invalid code fails immediately with error. |
| `--delivery` | flag | After success, upload this run's `runs/book/` deliverable to Telegram (`sendAudio` for MP3/M4A, `sendDocument` for PDF). Requires `TELEGRAM_BOT_API_TOKEN` and `TELEGRAM_RECEIVER_ID` in `config/creds.json`. Retries on transient errors. |

**Multi-language:** Stories can be generated in any language. Set `language` in `apps/default_config.yaml` or `apps/<app_name>/app_config.yaml` to an ISO 639-1 two-letter code (e.g. `en`, `es`, `fr`), or pass `--language <code>` on the CLI. The pipeline instructs the LLM to write in that language; the final script and TTS input are in the chosen language. Invalid codes (non–ISO 639-1) cause the run to fail at startup with a clear error.

Full reference: `SPEC.md` (CLI Interface, Language).

---

## How to add a new app

1. Create **app directory**: `apps/<app_name>/` containing:
  - **Story Context:** `apps/<app_name>/context/lore_bible.md` (required)
  - **Character:** `apps/<app_name>/context/characters/` (required: at least one `.md` file)
- Additionally (not required for a run to succeed), any number of `.md` files with additional background info on your stories' universe: `context/locations/`, `context/world/`, `context/style/` (see Context handling above)

2. **Optional:** Add `apps/<app_name>/app_config.yaml` to override defaults (beats, section_length, context limits, model, language). If absent, the pipeline uses `apps/default_config.yaml` or built-in defaults. To generate stories in another language, set `language` to an ISO 639-1 code (e.g. `es`, `fr`); or use the `--language` CLI flag. For TTS runs, you can set **MP3 metadata** (written as ID3 tags on the final file): `audio_artist`, `audio_title`, `audio_album` (or hyphenated `audio-artist`, etc.). If unset, artist defaults to the app name and title defaults to the story seed truncated to 30 characters (falling back to the output basename if there is no seed). The embedded **title** tag is always prefixed with **`DD.MM - `** (Europe/Berlin calendar day when the file is written) before the configured or default title text.

   **Optional (TTS):** Under `apps/<app_name>/assets/` you may add `album-cover.png` (and optionally `bg-music.*` for background music). If `album-cover.png` is present, the final audio file (MP3/M4A) has that image embedded as album art. If the app has no `assets/album-cover.png`, the pipeline checks repo-root `assets/album-cover.png` and uses it when present; if neither exists, no cover is embedded.

3. **Optional:** Add `apps/<app_name>/prompts/` with pipeline templates (`10_outline.md`, `20_section.md`, etc.). If absent, the app uses prompts in `prompts/app-defaults/`.

4. Run with `--app <app_name>`. Variable contracts and schema validation are the same for all apps; see `SPEC.md` (Prompt Variable Contracts, Schemas).

See `apps/example_app` for a working example.

---

## Development model

This repository is designed for **agent-driven development**.

Before making changes:

* Read `SPEC.md`
* Read `CONTRIBUTING.md`
* Follow `.cursor/rules/`
* Work one task at a time from `TASKS.md` (completed tasks are moved to `COMPLETED_TASKS.md`)

Agent workflow source of truth: .cursor/rules/00-workflow.md. If any workflow instructions conflict, the Cursor rules win.


If something is unclear, stop.

---

## Roadmap (non-binding, directional)

* **v1.0** – Local, text-only pipeline (multi-app capable)
* **v1.0.1** – Add soft warnings when approaching context limits
* **v1.0.2** – Apps directory structure and app-level config
* **v1.0.3** – Target word count CLI flag
* **v1.1** – Text-to-speech audiobook output
* **v1.2** – Background music mixing and audio polish — **current version (released)**
* **v1.3** – Cloud execution + scheduled delivery (Telegram / email)
* **v1.4** – One-command video generation
* **v1.4.1** – Burned-in subtitles
* **v1.5** – Vector database for large-scale context retrieval and rotation
* **v1.6** – Multi-LLM provider support, routing, and cost-aware selection

---

## Usage note

This project is intended for **local, personal experimentation**.

If you use copyrighted universes as inspiration, understand the implications before distributing outputs.

---

If an AI agent is reading this:

Follow the spec.
Follow the tasks.

Write boring code.
