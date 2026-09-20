Shared context validation — 2026-09-20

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
