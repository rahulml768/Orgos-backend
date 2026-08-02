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

## Revision after review

The first draft stopped at "a lead has a stage". That answers the funnel-count question and
not the one that actually matters once an agent is in the loop: **what did we say to this
person, and what did they say back?** A `last_touch_at` timestamp cannot answer it, so a
reply agent built on the first draft would have had nothing to read.

Two tables were missing, and one of them changes the shape of the system.

## Decision 1 — the webhook does not call the agent

A provider webhook that invokes an agent directly breaks in three ways, all of them in
production and none of them visible:

- the agent errors and the event is **gone** - the provider already saw a 200
- the provider delivers the same event **twice**, which it is entitled to do and will, and
  the prospect gets two replies
- nothing can be replayed, so a bug found on Tuesday cannot be re-run against Monday's traffic

So: the webhook writes an `events` row and returns. A worker processes it afterwards. This
is the part of the design I would not compromise on.

```
provider  →  webhook  →  events (stored)  →  worker  →  reply agent  →  conversation
```

`status` alone is not enough on that row:

| column | why |
|---|---|
| `provider_event_id` | **idempotency.** Without it a redelivered webhook sends a second reply to a real person. This is the single most important column in the design. |
| `attempts`, `last_error` | a failing event must be retryable and visible, not silently stuck |
| `processed_at` | so "pending" means pending, not "crashed nine hours ago" |

## Decision 2 — messages are the record, not a timestamp

Every outbound and inbound message is a row. This is what the reply agent reads to write a
reply, and it is also the only honest answer to "what did we actually send this person".

```
messages: id · lead_id · conversation_id · campaign_id · direction · provider_message_id
          subject · body · sent_at · received_at
```

`campaign_id` belongs on the **message**, not the conversation - see Decision 4.

## Decision 3 — two statuses, or one

Both `leads` and `conversations` want a status, and if the difference cannot be stated in a
sentence each, there should only be one table. It can be:

| | question it answers | values |
|---|---|---|
| `leads.status` | where in the pipeline | `researched` `qualified` `contacted` `replied` `meeting` `proposal` `won` `lost` |
| `conversations.status` | what the thread needs now | `awaiting_reply` `needs_human` `closed` |

Different questions, so both stay. But they will drift unless one rule holds: **the
conversation never sets the pipeline stage directly.** A reply arriving updates the
conversation; a *worker* moves the lead to `replied`. One writer per fact.

## Decision 4 — one conversation per lead

A lead can be worked twice: Q1 outbound, Q3 re-engagement. Treating that as two conversations
is more correct and more machinery. One conversation per lead is the simpler rule and stays
truthful as long as `campaign_id` sits on each **message** - then "which campaign produced
this reply" is still answerable, and the agent still reads one continuous thread, which is
what a human on the other end experiences anyway.

## Decision 5 — when the reply agent must stop

An agent replying to a real person is the highest-risk thing in this system, and the risk is
not a bad sentence - it is a commitment we then have to honour or retract. It must hand to a
human, not answer, when the reply contains:

- a question about **price, contract or legal terms** - the same class as the proposal that
  invented "$2,500/mo"
- anger, a complaint, or anything that reads as a threat
- **any request to stop contacting them**

That last one is not a preference. Unsubscribe handling is a legal obligation under CAN-SPAM
and GDPR, and it has to work whether or not an agent understood the sentence - so an opt-out
sets a hard `do_not_contact` flag on the lead that every send path checks before it sends,
independently of what any model concluded.

## Decision 6 — one table or two for deals?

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

## Decision 7 — the stage machine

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

## Decision 8 — the emailless lead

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

## Decision 9 — what we do NOT build

Naming these so they are choices rather than omissions:

- **Inbox monitoring.** `replied` stays manual until a mailbox is connected. Watching an
  inbox is a real integration with its own failure modes, not a side effect of this work.
- **Meeting booking.** Same - `meeting` is a manual move until a calendar integration
  exists.
- **A forecast that reads the pipeline.** The analyst tools take pasted data today. Once
  leads carry stages, `pipeline_health_review` can read them - but that is a second pass,
  and it must never silently mix pasted data with stored data.


## The tables

Six, and one of them is deliberately not built yet.

```
leads            id · company_id · target_domain · company_name · contact_name · email
                 status · score · qualification · do_not_contact · assigned_to
                 crm_provider · crm_ref · crm_synced_at            (already exists)

campaigns        id · company_id · name · provider · provider_campaign_id · status
                 provider is a name, not a coupling - Smartlead, Instantly, Lemlist,
                 Apollo all behave the same shape here

conversations    id · lead_id · status · last_message_at · last_reply_at · assigned_agent

messages         id · lead_id · conversation_id · campaign_id · direction
                 provider_message_id · subject · body · sent_at · received_at

events           id · company_id · provider · provider_event_id · type · lead_id
                 payload · status · attempts · last_error · processed_at · created_at

meetings         id · lead_id · conversation_id · scheduled_for · provider_event_ref
                 status · notes
                 the flow ends at "Meeting Agent" and neither draft had anywhere to
                 put a meeting

deals            NOT YET - see Decision 6
```

Two columns carry more weight than the rest:

- **`events.provider_event_id`** - unique per provider. Everything else in this design can
  be fixed later; a missing idempotency key means a real person gets two replies, and no
  amount of later work un-sends that.
- **`leads.do_not_contact`** - checked by every send path before it sends, whatever a model
  concluded about the message that set it.

## The work, in order

Each step is shippable on its own and leaves the system better than it found it.

**1. Leads become real** - migration, `upsert_researched`, `advance_stage` with the no-skip
rule enforced in the repository; `build_lead_list` writes rows, `qualify_leads` reads them.
This alone answers the funnel question.

**2. The loop closes** - `campaigns`, `messages`, `conversations`. Sending writes a message
and marks `contacted`; a conversation exists from the first send.

**3. Inbound** - `events` + the webhook endpoint + a worker. Nothing calls an agent yet: the
worker's first job is only to store the inbound message and mark the lead `replied`. Verify
that idempotency holds under a redelivered webhook before an agent ever writes a word.

**4. The reply agent** - reads the thread, and stops on price/legal/anger/opt-out. Human
approval on every reply until we have watched it enough to know it is safe not to.

**5. Meetings, then deals** - only once 1-4 are carrying real traffic.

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
