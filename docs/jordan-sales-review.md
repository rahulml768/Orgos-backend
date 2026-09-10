# Sales Jordan review — 10 September 2026

Reviewed the Sales Development Rep in `app/agents/sales/sdr.py`, contact enrichment,
qualification writeback and the handoff to Casey. Existing `live_jordan_*` scripts
exercise the marketing creative designer; the new `scripts/live_sales_jordan.py`
specifically exercises the sales agent.

## Fixes

- Missing, boolean, out-of-range or malformed scores no longer count as evidence.
- Unknown dimensions use a true optimistic bound before disqualifying a lead.
- Qualified totals exclude rejected and uncertain leads. Disqualification no longer
  increments `moved_to_qualified`; memory records the actual qualified count.
- Qualification echoes stable lead IDs. Ambiguous company names cannot select a
  different person's lead, duplicate returned IDs are written once, and a failed
  score save does not advance the lead.
- Inbound inquiry text is included in qualification. Warm introductions are matched
  by ID even when the model embellishes the displayed company name.
- Uncertain leads receive a research next action rather than a premature email task.
- Contact lookup tries usable candidates instead of stopping at the first locked
  or invalid address. Verified candidates take priority.
- Contact attachment uses the exact tenant-scoped lead ID, including when the
  company has no domain. Existing contacts and suppressed/closed leads are protected.
- Hunter's inconclusive results stay unknown instead of becoming undeliverable.
  This follows [Hunter's verification status definitions](https://help.hunter.io/en/articles/6103281-what-are-the-possible-verification-statuses-for-an-email).
- Lead-count input is bounded and malformed model rows are filtered.
- Updated an outdated delegation test: current shared-agent behavior allows
  coordination at depth 1 and prevents recursive consultation at depths 2 and 3.

## Live evidence

The final probe fetched the public Zoho and Freshworks websites and made two real
Cerebras model calls through the application's LLM adapter. The actual Jordan
lead-list and qualification methods produced two leads and saved both scores into
an isolated in-memory repository. Both leads correctly remained `needs_research`:
public product information did not establish buying urgency, authority or budget.
The qualified count was zero and matched the stored verdicts.

This is a public-data live component test, not a production end-to-end delivery
test. Search discovery is replaced by a fixed set of freshly fetched public sites;
company memory, live contact enrichment, production writes and email delivery are
not exercised. Automatic approval review rejected the original probe that would
send private workspace context to external search/model integrations. The revised
probe sends only public website text and synthetic prompts.

Following the user's installation request, Sales was installed in **Agentra**
through the application's existing installer. A fresh live verification found:

| Check | Result |
| --- | --- |
| Leads table | Available |
| Requested Gmail sender `rahulmittal.768@gmail.com` | Connected |
| Sales department | Active; five agents installed |
| Active sales Jordan node | Present; runtime and lead tools verified |
| Reporting hierarchy | Dana leads Jordan, Casey, Morgan and Sam; verified |
| Sales workflows | Five available |
| Apollo or Hunter | Not connected |
| `sales_automation` and `sales_enrollments` tables | Unavailable; migration 116 pending |

Sales installation is complete. Automatic email delivery still needs migration
116 and Casey's automation settings; finding buyer emails needs an enrichment
provider. No email was sent and no production lead was changed by these tests.
The latest raw result is `storage/agentra-sales-installed-check.json`; the earlier
pre-installation result remains in `storage/live-sales-jordan.json`. The script exits
nonzero when setup blockers exist, even if the live research checks pass.

## Regression validation

117 focused tests passed across sales Jordan hardening, contact enrichment, warm
paths, sales department workflows, email automation, lead stages, readiness,
provider events and conversations. Two existing Supabase deprecation warnings were
reported. `git diff --check` passed.

Run the public-data probe again:

```powershell
venv/Scripts/python.exe scripts/live_sales_jordan.py --company-id <workspace-id>
```

Production email activation requires applying migration 116,
connecting an enrichment provider for company-only leads and
configuring Casey's messages. See `docs/jordan-sales-automation.md`.
