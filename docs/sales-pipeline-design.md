# Sales pipeline: carrying one lead from research to won

Draft for review. Nothing here is built yet.

## The problem

Every step of the flow already exists as a tool. The thread between them does not.

```
asked for   :  Lead Research → Qualification → Outreach → Reply → Meeting → Proposal → Won → Projects
what we do  :  document      → document      → sent     →  ?    →   ?     → document  →  ?  →  ✗
```

`build_lead_list` researches fifty companies, publishes a spreadsheet and forgets them.
`qualify_leads` scores leads that were pasted back in by hand. `send_outreach_email` sends
and records nothing against anyone. `write_proposal` writes a document that is not attached
to a deal, because there are no deals.

So this question cannot be answered today, and it is the only question a founder asks about
a pipeline:

> *of the fifty leads we found last week, how many were emailed, how many replied, how many
> have a meeting, and what is in the proposal stage?*

The gap is not agents or tools - there are 27 of them and they are good. The gap is that
nothing has a **row** with a **stage** that moves.

## What already exists

Worth being precise, because a lot of this is done:

- **`leads` table** (migration 060) with `status`, `score`, `qualification`, `assigned_to`,
  and CRM sync fields (`crm_provider`, `crm_ref`, `crm_synced_at`, `crm_error`). It is
  well-designed and already anticipates a CRM becoming the system of record.
- **`LeadRepository`** with `capture` / `find_by_email` / `list_for_company` / `update` /
  `counts_by_status`.
- **Five sales workflow templates** that already chain steps with human approvals, including
  one that crosses Marketing → Sales inside a single run.
- **Orchestration**: CEO → Alex → Sales Director → specialist works today.

And the part that surprised me: **no sales agent writes to `leads` at all.** The table is
used only by Marketing - demand gen, campaign manager, account manager - for people who
filled in a form. Sales produces spreadsheets.

## Decision 1 — one table or two?

A lead and a deal are not the same thing. A lead is a company we might sell to; a deal is a
specific opportunity with a value and a close date, and one company can produce several
deals over years.

**Recommendation: two tables, but build `leads` first and `deals` only when a deal is worth
money to somebody.** Reasons:

- The whole flow up to "Proposal" is about a lead. Only "Deal Won" needs a deal.
- A `deals` table without a CRM connected is a second place to keep numbers that nobody
  reconciles - which is how a pipeline report starts disagreeing with reality.
- Splitting later is cheap; merging later is not.

So: extend `leads` now, add `deals` in a second pass once the lead half is real.

## Decision 2 — the stage machine

Today's `status` is `new | qualified | contacted | converted | disqualified`. That was built
for inbound forms and does not describe outbound.

Proposed stages, one per real event:

| stage | means | set by |
|---|---|---|
| `researched` | we found this company; nobody has been contacted | `build_lead_list` |
| `qualified` | scored against the ICP and worth pursuing | `qualify_leads` |
| `disqualified` | scored and not worth pursuing | `qualify_leads` |
| `contacted` | outreach actually left the building | `send_outreach_email`, `add_to_outreach_campaign` |
| `replied` | they answered | `write_followup_reply` (founder pastes it) |
| `meeting` | a call is booked | manual, or a calendar integration later |
| `proposal` | a proposal exists for them | `write_proposal` |
| `won` / `lost` | closed | manual, or `close_plan` on confirmation |

Two rules that keep this honest, and they matter more than the list:

1. **A stage is only ever set by the thing that actually happened.** `contacted` is written
   by the send path, not by the tool that wrote the email. A drafted email is not contact.
2. **No agent may skip a stage forward.** Moving to `proposal` from `researched` means the
   middle never happened, and a pipeline report built on that is fiction.

Both are checkable, which is the point - the same lesson as the SEO work, where every guard
that was only an instruction failed.

## Decision 3 — the emailless lead

`build_lead_list` deliberately returns a buyer **role**, never a personal email, and that is
correct - inventing `firstname@company.com` is the fabrication class we spent this week
removing.

But `leads` is keyed on email: `unique (company_id, lower(email)) where email is not null`.
Researched leads have no email, so nothing stops the same company being researched three
times and appearing three times.

**Proposal:** add a second uniqueness key on the company being sold to.

```sql
alter table leads add column target_domain text;   -- normalised: "acme.com"
create unique index idx_leads_company_target
    on leads(company_id, target_domain) where target_domain is not null;
```

`target_domain` is derivable from research and stable, where a company *name* is not
("Acme", "Acme Ltd", "ACME Trailers"). Where research gives no domain, the lead is still
written but cannot be deduped - and that is honest rather than merging two companies that
share a name.

## Decision 4 — what we do NOT build

Naming these so they are choices rather than omissions:

- **Inbox monitoring.** `replied` stays manual until a mailbox is connected. Watching an
  inbox is a real integration with its own failure modes, not a side effect of this work.
- **Meeting booking.** Same - `meeting` is a manual move until a calendar integration
  exists.
- **A forecast that reads the pipeline.** The analyst tools take pasted data today. Once
  leads carry stages, `pipeline_health_review` can read them - but that is a second pass,
  and it must never silently mix pasted data with stored data.

## The work, in order

Each step is shippable on its own and leaves the system better than it found it.

**1. Leads become real (the whole value is here)**
- migration `067_sales_pipeline.sql`: `target_domain`, widen `status`, `stage_changed_at`,
  `last_touch_at`, `pipeline` jsonb for the per-stage trail
- `LeadRepository.upsert_researched()` and `advance_stage()` with the no-skip rule enforced
- `build_lead_list` writes rows and returns how many were new vs already known
- `qualify_leads` reads stored leads when none are pasted, writes score + stage

**2. Outreach closes the loop**
- `send_outreach_email` / `add_to_outreach_campaign` mark `contacted` and stamp `last_touch_at`
- `write_followup_reply` marks `replied`

**3. The question gets answered**
- one tool - `pipeline_status` - that reads stages and returns the funnel with real counts
- `pipeline_health_review` prefers stored leads, and says which source it used

**4. Deals, only then**
- `deals` table, `write_proposal` attaches to one, `close_plan` closes it

## What I would check before starting

- **Is a CRM going to be connected?** If HubSpot or Zoho is coming soon, `deals` should
  probably never exist here and stages should sync outward instead. The `leads` table already
  has the fields for that. This changes step 4 completely and is worth answering first.
- **Who owns a lead?** `assigned_to` exists and is unused. If everything is agent-run for
  now, leave it null rather than inventing an owner.
- **How many leads per run?** Fifty researched leads per segment, run weekly, is 2,600 rows
  a year per company. Fine. But `build_lead_list` currently has no cap tied to what a human
  can actually work, and writing rows makes that visible.

## Risks

- **A stage that lies is worse than no stage.** If `contacted` is set when an email was
  drafted rather than sent, every number downstream is wrong and nobody can tell. This is why
  the writes belong on the send path, and why the no-skip rule is enforced in the repository
  rather than asked for in a prompt.
- **Two sources of truth.** The moment both pasted data and stored leads feed a forecast,
  they will disagree. Whichever is used must be named in the output.
- **Silent no-ops.** If `build_lead_list` writes leads and the write fails, it must say so in
  the result, not log and continue - the same failure we just fixed in the audit, where a
  check ran and nobody was told.
