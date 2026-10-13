# Shared Marketing foundation

Apply `migrations/127_marketing_foundation.sql` and restart the backend.
The frontend exposes **Marketing foundation** on AI Departments when Marketing
is installed. Owners, admins and the Marketing head can prepare and edit; other
Marketing authorities can read. Other departments cannot access these endpoints.

Manual Prepare creates five documents from saved company profile/facts, search preferences
and recorded brand/research notes: product information, marketing strategy,
competitor analysis, brand voice and content strategy. These are evidence-based
starting drafts, not a new crawl or autonomous strategy generation. Missing facts
stay explicit. A source link identifies stored provenance, not independent verification.
Repeated preparation fills missing documents and never overwrites existing edits.

Review/edit a document and save it to mark it reviewed. Every edit advances its
version, records the editor and update time, and keeps preparation sources. A
stale save returns 409; copy the unsaved edit, cancel, reload, then reconcile.
Blank content can intentionally remove obsolete guidance.

Saved documents enter Marketing specialist/director prompts, nested content JSON
calls, long article writing, the autonomous Marketing director review and Alex's
prompt when Marketing is installed. Each new prompt reads current documents.
Already running model requests are not changed retroactively. Own-company context
is excluded from nested foreign-site writing. Guidance cannot grant action
permissions or certify competitor claims/metrics. Draft guidance needs verification;
reviewed guidance supersedes older brand memories where they conflict.

The store is tenant-scoped with service-role-only database access and API RBAC.
API reads/writes report errors rather than pretending edits persisted. Agents retain
their existing context if the store is unavailable; the backend logs that limitation.
The five documents have a 6,000-character limit each and are passed without further
truncation to these prompts. They are snapshots: profile/research changes do not
silently overwrite them. Review them when company facts or strategy change.

## Automatic setup

Installing Marketing, or finishing onboarding research after Marketing was installed,
enqueues a persistent setup job. The API returns immediately. The job reads/crawls
company facts where needed, discovers up to four proposed competitors from returned
search URLs and exact source quotes, ensures brand strategy/voice, reuses or writes
the existing four-week growth plan, and generates five readable Markdown documents.
The model labels inferred positioning and unknown facts. Candidate/source validation
does not independently prove a product is a direct competitor or all generated prose
is accurate; review the drafts. Discovered rivals remain proposals, not silently
inserted founder-approved search preferences. No competitor names are hardcoded.

Setup status (research/planning/documents, ready/failed) is exposed by the API and
polled by the panel. The heartbeat retries unfinished jobs; a compare-and-swap lease
excludes other workers for 45 minutes and fences progress/completion. There are at
most three attempts. A failed job can be retried by an authorised Marketing editor.
Auto-generated documents can replace only unreviewed drafts at their expected
version; reviewed edits remain unchanged. The existing growth-plan writer has an
in-process guard against duplicate signup/install writers. This guard is not a
distributed lock across replicas. The existing founder-plan/department workers still
own dated task execution, monitoring switches, dependencies and external-action policy.
A 30-day plan does not certify that 30 days of work ran or that any post was published.

Setup also maintains one progress-card message in Alex's existing growth-plan thread.
The install API includes `setup_session_id` on the returned Marketing department.
Installing Marketing from AI Departments opens that chat after refreshing the team
list. Other departments stay on the list; new-user onboarding keeps its existing
steps and opens the plan when onboarding completes. A plan-thread creation failure
leaves the successful installation on the department page instead of reporting a
false installation failure.
The card polls current setup/document status; saved documents are shown only when the
database returns them. At planning time, readable connected GA4/Search Console reports
are included in the foundation evidence. Missing/unreadable accounts are labelled and
do not block drafts. Connect buttons use the existing user-controlled OAuth flow.
Connecting after the report-read does not rewrite a completed plan automatically.

For existing Marketing installations, use **Research and prepare automatically**
once to queue setup. New installations queue it automatically after migration 127.
If an older copy of migration 127 was already applied, rerun the updated script to
create the setup-job table. No live migration, deployment, public publishing or
paid-spend action is performed by this code-change session.

## Workspace observation — 13 October 2026

The saved Zavorik Marketing pass starting at 10:16 IST completed with status ok,
review quiet and no newly completed steps. It records two blocked mission steps:
the Google Slides deck lacked its required shareable link, and the competitor
dossier lacked its required sourced Markdown file. The remaining three steps are
dated 14–16 October. It records 61 drafts, no connected social channels and zero
published posts. The Windows Marketing task is present and Ready. This is a local
status observation, not proof of current production worker deployment. Automatic
foundation setup does not by itself repair these already blocked steps or connect
publishing accounts.
