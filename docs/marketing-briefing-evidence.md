# Marketing evidence in the existing morning briefing

The existing briefing now appends deterministic Marketing sections for recent
completed mission steps, currently blocked steps and explicit founder decisions.
The model cannot shorten away these sections. Both model and template briefings
include them. Marketing work/blockers can trigger a briefing; unanswered questions
alone retain the existing no-daily-nag behaviour.

Prepared work carries links only for files that resolve in the current company's
deliverable storage. Links open the authenticated `/deliverable` frontend page,
which uses the existing tenant-scoped download endpoint. Missing files receive no
download link. Completed-step status is reported separately from verified file
availability. External links, content correctness and production publishing are
not certified by this file-existence check.

Blocked reasons are read from the saved step, without the earlier 260-character
cut. Founder decisions use recorded `needs_founder`, unanswered Marketing questions,
and receipt approval IDs checked against currently pending approvals. An already
resolved approval is not reintroduced from an old receipt. Test receipts are
excluded. No new feed, schedule, database migration or external notification is
created by this change; the existing briefing delivery paths carry the text.

Deploy both backend and frontend for these file links to work. Local-only files
are available only from the backend host that actually stores them; this change
does not upload local artifacts to production.
