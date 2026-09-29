# Promises from sent mail

Alex reads the founder's **sent** mail for things they promised to do ("I'll send the
pricing comparison by Friday"), keeps them on a ledger, and prepares the promised work
before it is due. Previously, proactive work started only from mail that arrived
(`source = 'inbox'`) and from reports. Sent mail was read only for the relationship
graph, and only its To header was used.

## Activation

1. Apply `migrations/121_sent_commitments.sql` after 120, then restart the backend.
2. Mailbox reading must already be on (`gmail_sync_state.enabled`).
3. An owner or admin turns it on from **Alex → Promises you made**, or calls
   `PUT /api/v1/proactive/promises/settings {"enabled": true}`.

This is a separate consent (`commitments_enabled`, off by default). It does not reuse
`sent_enabled`, because migration 115 promised that that flag reads recipients only.
Turning the new flag on brings sent mail into the sync, including a first backfill of
`backfill_days`. Turning it off stops new reading immediately. Promises already recorded
stay on the ledger.

## Pipeline

| Step | Where | What it does |
| --- | --- | --- |
| Sync | `GmailInboxSync._fetch` | Adds an `in:sent` query when `sent_enabled` or `commitments_enabled` is on. The sent folder has its own first backfill (`sent_backfill_done`). |
| Read | `SentCommitmentReader` (heartbeat step "sent promises") | Makes one small model call per sent message, oldest first, 12 messages per workspace per pass, over the last 14 days. Reads only the new text above the quoted history. |
| Record | `CommitmentRepository.add_from_email` | Writes `commitments` rows with `origin='sent_email'`, `owner='founder'`, the recipient, a due date, a kind, and the founder's exact sentence (`evidence`). A fingerprint prevents duplicates. |
| Settle | same model call | A later sent message on the same thread that delivers the thing closes the promise. |
| Prepare | `ProactiveWorkService` | Up to 5 open promises from the last 21 days (soonest due first) become `proactive_work` jobs of kind `commitment`. They get their own budget of 5 per day, on top of the 3 for other job kinds, and are claimed first. |
| Deliver | same | A document plus an Alex chat that starts with "You promised X - due Y" and quotes the sentence. |

## Follow-through (migration 122)

Apply `migrations/122_promise_follow_through.sql` after 121.

**A promise is an instruction to Alex.** Alex handles a promise the way he handles
the same request in chat. He may put teammates to work with `delegate_to_specialist` and
`delegate_to_department`: several of them, across departments. For example, a deck from
the presentation specialist, its visuals from the designer, and the numbers from a sales
analyst. He writes a reply, meeting proposal, intro or short answer himself.

- **Delegation limits.** Up to `promise_work.MAX_DELEGATIONS` (3) delegations per promise,
  enforced in code by the same cap as the daily review.
- **Nothing outbound.** Every teammate reached from here runs restricted
  (`EmployeeAgent._apply_restriction`): it can research and write, but cannot post, send
  or spend.
- **No new departments.** `coordinate_departments` is not offered, because it creates
  departments. A department the workspace does not have yields a proposal, not a new
  department.
- **Other proactive work unchanged.** Inbox and report jobs still cannot delegate at all.

`promise_work.team_work` reads what each teammate delivered from Alex's delegation
actions, rather than from his summary of them:

- **Content.** Alex's own markdown is a cover note (who made what). Each teammate's work
  is attached under it as `## From <name> (<role>), <department>`.
- **Credit and files.** `prepared_by` credits them all, and their files become the job's
  artifacts.
- **Grounding check.** It runs on what Alex wrote, with the teammates' work counted as
  evidence, so an email quoting their figures is grounded.

**Work is not lost.** If teammates delivered real work but Alex's JSON wrapper is broken,
or he returns `no_work` after delegating, their work is still handed over. In the
`no_work` case his reservation is added as "Alex noted: ...". A retry would make them
redo everything. With nothing delegated, a broken wrapper is a failure to retry, and
`no_work` is honoured.

A deck in the founder's Drive (an external artifact) never gets an email, because the
founder decides who may see it.

**Approve and send.** Alex may return an `email` alongside the work. For a specialist's
text deliverable, one small model call writes a covering email instead.
`promise_work.valid_email` refuses anything with a placeholder (`[date]`, `{{name}}`,
`TBD`) or the wrong length. An unusable email drops only the one-click send; the prepared
work is still delivered. At delivery, `raise_send_approval` creates exactly one
`promise_reply` approval per job:

- The job records it in `approval_id`. After a crash, the approval is found again by
  `payload->>work_id`.
- The sending mailbox is the one the promise was made from. If that cannot be told (two
  mailboxes and no match), no approval is raised and the chat says why.

When approved, `ApprovalService._execute_promise_reply` sends through the shared
`_send_from_mailbox`: threaded when the thread is known, from the settled account. Only a
real send closes the promise. The founder's edits to subject and body are what goes out.
Slack and WhatsApp cards show what was promised and the full text.

**Reminder.** `PromiseReminder` (heartbeat step "promise reminders") runs after
preparation. Between 09:00 and 20:00 company time, it sends one message per workspace
listing open promises due today or tomorrow. Each line shows the promise's state: draft
ready to approve, approved, prepared, being prepared, not prepared, or needs you. Each due
date is reminded once (`reminded_for`), and a moved due date is reminded again. A reminder
is marked only after a channel accepted it. It is not broadcast to Slack.

## What is never treated as a promise or as work

Reported from real use: drafts appeared for emails with no promise in them, and for
promotional mail (an NGO appeal, a HirisTech sign-up email).

**Sent mail (promises).** These are skipped before any model call
(`not_a_conversation`):

- mail sent through a mailing tool (`List-Unsubscribe`, `List-Id`, `X-Campaign-Id`,
  `Precedence`);
- calendar responses and automatic replies.

A promise is recorded only if all of these hold:

- the model marks it `certainty: "definite"`; a missing value counts as not definite;
- its quote is not a question;
- its quote is not an offer or a conditional ("happy to…", "if you want I can…",
  "feel free…", "should I…", "I can help…").

A real promise followed by "let me know if you need anything" is still a promise.

**Inbox mail (proactive work and reply drafts): decided from content, learned from the
mailbox.** Headers, Gmail tabs and sender domains decide nothing on their own, because a
platform sends a real person's message and its own blasts from the same address. On the
founder's own mailbox, every hirist.tech mail in two months was a template, including
"Hi Rahul, Opportunity at WITS Innovation Lab looks like a strong fit". That exact message
arrived about ten times with different subjects. Gmail tabs were off, so there was no
Promotions label to rely on.

`mail_work_gate.classify` asks one small model call, given:

- the message itself: sender, Reply-To, subject, body;
- labels and bulk headers, passed as hints only;
- `sender_history`, learned from this workspace's mailbox:
  - how many messages this sender sent in the last 60 days;
  - how many of them are near-identical to this one (the same template);
  - whether the founder has ever written to this address.

It returns a category:

| Category | What happens |
| --- | --- |
| `person_waiting`: a named person wrote directly | Work, and eligible for an email reply draft |
| `platform_message`: a named person wrote through a job site, marketplace or tool | Work, but the prepared reply is to post on the platform, never an email (the notice address reads nothing) |
| `service_alert`, `obligation` | Work |
| marketing, newsletter, account notice, receipt, social, other | Not work: recorded `ignored` with the reason, never re-asked, no budget used |

An unreadable answer is not work. A failed call leaves the message for the next pass.
At most 6 new messages are checked per tick, and jobs queued before the gate are checked
once before research.

The inbox reply drafter uses the same classifier and drafts an email only for
`person_waiting`. Forwarded mail is never second-guessed, because forwarding it was the
founder asking for an answer.

## One verdict per message (migration 123)

The "Waiting on a reply" list showed a crowdfunding appeal, F6S and LinkedIn post notices,
a hackathon mailer and a hirist job alert. Alex had also asked which address to reply
from for a GitHub notification. Each reader of the mailbox asked its own question, and
junk passed whichever check was looser.

`MailClassifier` (heartbeat step "mail classifier", right after the judge) classifies each
inbox message once. It covers mail the judge surfaced or the ingest read as
correspondence, from the last 90 days, newest first, 15 per workspace per tick. The
verdict is stored in `inbound_emails.mail_category` / `mail_category_why`.

Every consumer reads that stored verdict:

| Reader | Behaviour |
| --- | --- |
| Waiting on a reply | Shows mailbox mail only when it is `person_waiting` or `platform_message`. Unclassified mail waits for its verdict; forwarded mail is unaffected. |
| Reply address question | Waits for the verdict. A non-person message is marked `n/a` and never asked about. An open question is closed with a note once no message to that address could still need a reply. |
| Reply drafter | Uses the stored verdict, and only calls the model if there is none. |
| Proactive work | Uses the stored verdict, and only calls the model if there is none. |

Without migration 123, every reader behaves as before.

## Guards

- **Quote must match.** A promise is recorded only if its quote appears verbatim, ignoring
  whitespace and curly quotes, in the message's own new text. Paraphrases and lines from
  the quoted history are refused.
- **Due dates are checked.** A due date must fall between the send date and one year
  after it. Otherwise it is null; dates are never invented. Relative dates resolve in
  the company timezone.
- **Some mail is skipped.** Mail to our own addresses and empty bodies are marked read
  without a model call. A failed model call leaves the message unread, so the next pass
  retries it.
- **State is checked again before research.** Consent and the promise's `open` status are
  re-checked, so a withdrawn consent or a closed promise is not prepared. Research
  re-reads the thread and returns `no_work` if the founder already delivered.
- **Meeting times are real.** Meeting promises get real open slots from
  `AvailabilityService` only when the calendar was actually checked. Otherwise the draft
  uses marked placeholders.
- **Nothing is sent without approval.** Research keeps the same read-only toolset as
  other proactive work, and specialists run restricted. The only send is a
  `promise_reply` approval that the founder approves.
- **Owner/admin only.** The endpoints require full workspace access, because this is the
  founder's own mail.

## API

- `GET  /api/v1/proactive/promises/settings` returns `{available, enabled}`.
- `PUT  /api/v1/proactive/promises/settings` takes `{enabled}`. It returns 409
  `MAILBOX_NOT_CONNECTED` if mailbox reading is off. Turning it on starts a first read in
  the background.
- `GET  /api/v1/proactive/promises` returns open promises, soonest due first, each with
  its `prepared` job state.
- `POST /api/v1/proactive/promises/{id}/close` takes `{status: done|cancelled}`.

## Not verified yet

Tests use a mocked database and a mocked model. Before claiming this works in
production, apply the migration in staging and run a real mailbox end to end: consent,
sent backfill, promise extraction, prepared work, and settlement by a later reply.
Extraction quality (precision and recall) on real sent mail has not been measured.
Specialist runs and the approve-and-send path also need a staging check with a real
Gmail account: a threaded reply, and a send from a secondary account.

**Known limits.**

- **Slack/WhatsApp edits.** "Edit by instruction" works only for `inbound_reply`.
- **Run time.** A promise with three delegations can take longer than the heartbeat
  step's 15 minutes. It keeps running in its thread; if it outlives the 20-minute lease,
  the job can be claimed again. The first run's save is then refused by the lease guard.
  For a `promise_reply`, edit the text in the app. The same limit applies to `chase_ack`.
