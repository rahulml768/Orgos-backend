Automatic work briefs — 2026-09-26

Every job now compiles a brief from the current user request before Alex and the
specialists start work. The compiler runs locally and adds no model or network call.
It extracts recognised format, audience, tone, language, length, exact CTA, supplied
facts and exclusions. Values retain their provenance: current request or earlier user
brief. Unrecognised wording remains in the original request for the existing agent to
interpret; unknown fields are not filled with invented facts.

For a follow-up such as `Isko short kar`, the brief preserves the previous user facts,
format, tone and CTA. A new word limit replaces the old limit; without a new number,
the instruction becomes “fewer words than the previous draft”. Explicit corrections
replace recognised fields. Other prior constraints are labelled as earlier, with current
instructions taking precedence. The previous assistant reply is an editing reference,
not a factual source. A new unrelated task clears the previous job's context.

The compiler masks quoted text and code when recognising task instructions, and avoids
turning prohibitions such as “do not write in Hindi” into a positive language choice.
It supports common English and Hinglish follow-ups and explicit field labels. It is
conservative, not a general natural-language parser. Missing essential details remain
for the existing agent to clarify; routine drafts do not acquire a new approval step.

Integration:

- `app/agents/auto_brief.py`: bounded compilation and rendering.
- `JobFile`: shares the brief with Alex, internal specialists, decomposers and nested
  writing calls; persists it even when no agent adds a decision or output note.
- `ChatService`: restores the persisted brief on follow-up turns.
- Blake's paragraph tools read the resolved format, including on terse revisions.
- External agents continue to receive only their permitted assignment and team rules.

The derived block has a 1,100-character ceiling and shares the existing 5,000-character
job-file budget. Current team rules have reserved space. The original user request
remains authoritative. The brief neither authorises an external action nor modifies
standing system prompts. It stays internal; the user receives the actual deliverable.

Validation: 134 targeted tests passed for compilation, persistence, correction handling,
topic resets, privacy, shared context and the existing writing/quality paths. Python
compilation and `git diff --check` passed. Live checks use `scripts/live_auto_brief.py`.

Live evidence:

- An initial full Alex/ChatService run preserved the brief across all three turns.
  Follow-up and topic-reset checks passed. The first turn failed because the harness
  blocked the draft email tool selected by Blake. The draft allowlist was corrected,
  and paragraph dispatch now also handles that tool-selection mismatch. Per-email
  paragraph requirements still preserve multiple separate emails.
- A fresh full run then failed at session creation: the QA company no longer exists
  and a read-only query returned an empty companies table. No replacement company was
  created. Full Alex validation on the final code remains incomplete for that reason.
- `venv/Scripts/python.exe -u scripts/live_auto_brief.py --model-only` passed all three
  final-code cases using real Cerebras calls and the production nested writer prompt:
  an 86-word initial paragraph, a 55-word revision retaining the CTA and required facts,
  and a 38-word unrelated task with the old subject absent. Provider traces confirm
  that the auto brief was present in all transmitted writing calls. This mode does not
  use ChatService or persist chats to the database.
- Final model trace: `storage/auto-brief-model-20260926-160459.json`.
- Earlier ChatService trace: `storage/alex-context-cases-20260926-113405.json`.
- Final ChatService failure log: `storage/auto-brief-live-verified.log`.

These checks validate instruction delivery, required wording, length and context
isolation. They are not an independent AI-content score or a full editorial assessment.
