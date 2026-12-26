# Story context
Seed:
{seed}

Language (ISO 639-1 code; the story is written in this language):
{language}

Lore bible:
{lore_bible}

Style rules:
{style_rules}

Location context:
{location_context}

Character context:
{character_context}

<!-- cache-break -->

# Trope removal prompt

## Required inputs
- seed (string, required)
- lore_bible (string, required)
- style_rules (string, required)
- banned_tropes (string, required)
- phrase_hits (string, required; where banned phrases were found, or "None.")
- numbered_script (string, required; every paragraph is prefixed with its number, e.g. "[12] ")

## Optional inputs
- location_context (string, optional)
- character_context (string, optional)
- language (string, optional; ISO 639-1 code of the story language)

## Purpose
Find every use of a banned trope or banned phrase in the finished script and replace it with something specific to this story.
Return paragraph-level edits only. Paragraphs you do not list are kept exactly as they are.

## Banned tropes
{banned_tropes}

## Banned phrases found
{phrase_hits}

Every occurrence listed here must be edited: reword the sentence so the phrase and close variants of it are gone, and keep the rest of the paragraph word for word. Style rules list all banned phrases.

## Rules
- Read the whole script first. A trope that runs through several paragraphs or recurs later must be edited in every place it appears, including callbacks to it.
- Match the idea, not only the wording: a disguised, renamed or translated version of a banned trope still counts.
- Report clear instances only. Do not polish, shorten or restyle paragraphs that contain no banned trope or phrase. An empty list is the correct answer for a clean script.
- The replacement must do the same story job (same outcome, same characters present, same injuries, deaths and possessions afterwards) by a different, concrete means. Never swap one banned trope for another.
- The replacement must stay consistent with the lore bible and with every paragraph you leave unchanged.
- Keep the narrator's voice, tense and language, and roughly the length of the text replaced. A longer replacement is allowed only when it turns a reported event into a scene.
- Keep date markers and other standalone marker lines.
- To delete a passage that nothing else depends on, use an empty replacement.

## Inputs for this step
Seed, lore bible, style rules, location and character context, and language are given in "Story context" above.

Numbered script:
{numbered_script}

## Output format
Output MUST be valid JSON.
Do NOT wrap in markdown.
Do NOT include commentary.

## Output schema
{{
  "edits": [
    {{
      "first_paragraph": <integer, first paragraph replaced>,
      "last_paragraph": <integer, last paragraph replaced; same as first_paragraph for a single paragraph>,
      "trope": "<which banned trope or phrase this was, max 15 words>",
      "replacement": "<full new text for these paragraphs, without paragraph numbers; separate paragraphs with \n\n>"
    }}
  ]
}}

## Validation rules
- Edits must not overlap: each paragraph belongs to at most one edit.
- Paragraph numbers must exist in the numbered script.
- Escape double quotes and newlines inside JSON strings.
- No additional keys are allowed.
