# Sales employee loop audit — 5 October 2026

Sales has an execution loop in `app/main.py`, running through the existing heartbeat.
It is more than an employee chat interface:

| Employee | Work in the existing structure |
| --- | --- |
| Dana | Weekly pipeline decisions, stalled lead triage, initiatives, escalation to Alex |
| Jordan | Account research, prospect lists, qualification and contact lookup tools |
| Casey | Direct lead email and replies in authorized workspaces, campaign configuration and follow-ups |
| Morgan | Meeting preparation and proposal drafts from recorded evidence |
| Sam | Weekly pipeline reporting and forecasting; unattended counts are calculated in code and attributed to the installed analyst |

The unattended loop researches and approaches prospects. When `guardrails.sales_delivery`
is enabled, lead email, answers and Sales scheduling messages send directly, with durable
delivery receipts. Other workspaces retain their approval gate. Form automation has its
own enabled sender and steps. See [direct delivery](sales-direct-delivery.md) for the latest test.
Having employees and tools installed does not prove that leads were found or emails sent.

## Repairs

- Failed or interrupted weekly prospecting can retry after 30 minutes during the
  workspace's daytime window, with at most three attempts per week. An escalation
  beside the work no longer hides its retry state. Existing prospect limits still apply.
- Failed, interrupted, or missing-closer meeting work can retry after its 30-minute
  lease. Completed prep, proposals and requests for call notes remain deduplicated.
  No meeting work starts if its durable signal could not be stored.
- Paused departments do not run. A failed weekly/stalled-lead review does not prevent
  preparation of booked calls during the same tick.
- Approval alone does not count as delivery in weekly reports or the director's
  follow-up history. Recorded execution failures remain failures.
- Outbound drafts have no sent timestamp and are explicitly labelled as unsent in
  conversation transcripts. Drafting does not hand the conversation back to the lead.
- The approval executor re-reads the tenant-scoped lead before sending or enrolling
  it, refusing opt-outs, closed leads, known undeliverable addresses, mismatched
  recipients and unavailable lead status.
- Successful one-off email delivery records its actual message and last touch, uses
  the stage repository rather than overwriting status, and preserves later stages.
  Tracking failures are reported separately from successful delivery. A stage change
  refused because qualification is missing remains visible in `tracking_warnings`.
- Provider campaign enrollment no longer marks a lead contacted. A provider SENT
  event owns that transition.
- The shared model caller retries an empty text/tool response once with a larger
  answer budget; Alex and employee runtimes can fail over on empty responses and
  transient outages. Tool-only responses remain valid and execute once.
- Dana's readiness tool now has its own table exporter. The previous implementation
  called a content-mixin method absent from SalesDirector and crashed in a real run.
- Restricted Sales roles declare their capabilities explicitly. Jordan can still
  save research and qualification when unattended internal work is enabled.
- Sam finishes a planned factual pipeline snapshot after the successful count tool,
  preventing a measured drift into unrelated image reads and blog approvals.
- Initial automation activation uses the database clock, matching lead capture.
  A real test exposed a seven-second client-clock difference that prevented enrollment.
- Gmail delivery survives secondary tracking failures and stores the warning without
  changing a confirmed delivery into a failed send. Contact before qualification
  requires an actual tenant-scoped sent-message record and marks qualification pending;
  reporting does not invent a qualified stage.
- Prospect-list searches preserve the owner's buyer segment without appending the
  seller's industry. A valid empty list is reported as no matching buyers, separately
  from a broken or empty structured model response.

No database migration is required for these code changes. Existing messages are not
rewritten; legacy draft rows with sent timestamps require separate reconciliation.

## Live evidence

A read-only check of the configured **Zavorik** workspace initially found all five active
employees, the Dana-to-specialist hierarchy, monitoring enabled, Gmail connected,
and all nine pipeline/automation tables available. It found zero leads, messages,
conversations, meetings, deals or enrollments. Automatic outreach has no enabled
configuration. Today's weekly prospecting signal failed with an empty model result
and was scheduled to wait until next week in the previous code.

The owner confirmed **B2B SaaS companies** and authorized a self-test to the connected
Gmail address. The buyer segment is now saved in the company profile. Casey enabled
the existing Gmail automation for new **form** inquiries, using one saved welcome
email; automatic sending of qualified cold prospects is disabled. One-off cold
outreach retains the approval gate.

The actual capture → enrollment RPC → worker → Gmail send ran against the configured
live workspace. The uniquely labelled email was read back from the receiving inbox;
one sent message and a completed enrollment were persisted. Contact tracking was
verified using that sent-message record. The labelled internal test lead was opted
out and disqualified afterward. An invalid blog approval produced by an earlier
Alex test was rejected. A researched agency outside the confirmed buyer segment
was disqualified; researched companies remain unqualified candidates.

Installed employee tests use the real model and database, including Dana's readiness,
Jordan's public-site research, Casey's draft sequence, Morgan's discovery plan,
Sam's pipeline review, and Alex's Sales delegation. Freshworks blocked its site read
with HTTP 403; the successful public-site research test used PostHog. Raw traces,
delivery evidence and the weekly retry outcome are saved under
`storage/sales-live-tests/production-*.json` (gitignored).

These business-runtime tests execute locally against live services. They do not
replace an authenticated production HTTP chat test. Export files produced locally
stay in local storage. Release verification uses the Railway deployment state,
HTTP health, and the commit version returned by `/health/renderer`.

## Repeat the read-only check

```powershell
venv/Scripts/python.exe scripts/check_sales_loop.py --company-id <workspace-id>
```

The JSON report is saved to `storage/sales-loop-check.json`. It contains counts and
setup checks, not message bodies or credentials. Status samples are capped at 1,000
rows per table. The script exits nonzero for setup blockers or execution issues;
an available schema is not a successful employee run.

Configure Casey's outreach through the existing tools/API described in
`jordan-sales-automation.md`. After deploying the backend, verify a successful
department signal and actual saved lead work before claiming the live loop is healthy.

Live scripts are explicit actions, not CI tests: `live_sales_runtime.py` executes one
installed role, `live_sales_weekly.py` runs only a due weekly review (or an explicitly
requested failed-work retry), and `live_sales_delivery.py --enable` configures inbound
automation and sends one labelled self-test to a connected account. The delivery
script refuses an existing enrollment instead of resending it.
