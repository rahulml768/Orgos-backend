Shared context validation — 2026-09-20

Automatic briefs — 2026-09-26: [auto-brief.md](auto-brief.md) describes the derived user
brief shared across Alex, specialists and nested writing calls, including follow-up persistence.

Content writer follow-up — 2026-09-26: see [content-writer-validation.md](content-writer-validation.md)
for Blake's natural-writing changes, final-copy AI measurement handoff and Alex live checks.

Recheck — 2026-09-22:

- Fixed cross-department selection: each team now receives its primary-agent fallback when it has no selected specialists, even if another team already supplied two specialists.
- An unrepresented team returns an explicit error before model calls instead of running a partial team session or creating a zero-worker executor.
- Added offline regression coverage for Marketing + Sales participation, original request and assignment visibility in both rounds and synthesis, and missing-agent cases.
- After the user requested live Alex cases, network-enabled Cerebras runs succeeded. The earlier network/approval block no longer applies.
- Added `scripts/live_alex_context_cases.py`: four two-turn cases through real ChatService, with labelled persisted chat sessions, provider auditing, per-turn checks and claim-gate traces. All actual LLM requests go to Cerebras; other provider attempts are blocked, not silently substituted.
- Fixed missing shared context in nested JSON writing calls and preserved both the start and trailing constraints of long earlier requests.
- Fixed community reply writing/gating using inconsistent comment contexts. Safe plain replies retain the user's output format; replies requiring human verification still show the warning.
- Suppressed conversational introductions for constrained output; explicit whole-reply word limits are counted and overlong Phase-2 drafts get up to two revision attempts before streaming. If revision fails, the original is retained rather than silently cut off. Per-draft limits remain model instructions, checked by the live harness.
- Added a cross-team synthesis review that distinguishes founder-provided facts from team-generated claims before presenting the final deliverable.
- 187 targeted tests passed; Python compilation and `git diff --check` passed. Two existing Supabase deprecation warnings remain.
- QA blocks outbound/business tools and disables conversation memory ingestion. Image requests are also blocked because this is a text/context harness; these attempts remain visible in the report but are not counted as outbound business actions. Image generation and real sending/publishing are not validated by these cases.

Refinements made during validation:

- Refresh employee prompt snapshots between tool rounds and read current notes when answering clarification callbacks.
- Give Alex, the marketing decomposer, and cross-team synthesis the shared record. Register cross-team assignments before rendering it.
- Strip database metadata from provider messages; retain job-file metadata locally for follow-ups.
- Carry a bounded excerpt of the actual previous assistant reply so specialists can revise the draft the founder saw.
- Enforce the 5,000-character render budget including headings and file names. Preserve constraints ahead of output pointers in rendering and persistence.
- Return independent snapshots and deduplicate assignments atomically.
- Give the claim validator the original request and delivered text; prevent future-tense internal handoffs from triggering a completed-send correction.
- Update workflow/messaging test doubles for the shared-context interfaces.

Validation:

- 88 targeted tests passed across job files, delegation, collaboration, chat mirroring, content routing, and claim checks.
- Python compilation and `git diff --check` passed.
- Live comment drafting: Quinn received the original pricing-comment request; the false correction did not recur in the fixed run.
- Live cross-team session: Marketing and Sales participants received the original request and assignment roster.
- Live two-turn follow-up: the specialist received the enterprise/no-discount context and previous displayed reply; the final reply had fewer words. No outbound tool was attempted in this final follow-up run.

Evidence is under `storage/`: `job-file-live-review-fixed.log` contains the passing comment and cross-team checks (and an earlier follow-up failure); `job-file-live-followup-final.log` contains the passing follow-up after the final fix. `job-file-live-turns.jsonl` records full recent turn traces.

The live harness uses real models and workspace data with an allowlist for draft/context tools. It blocks outbound sends, publishing, and scheduling, and disables QA memory capture. Live runs encountered Groq limits and Gemini HTTP 402 (depleted credits); fallback providers completed the checks. These provider account limits remain unchanged.
