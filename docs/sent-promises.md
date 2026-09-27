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

**Made by whoever Alex chooses.** For a promise that is a piece of work (`deliverable`
or `other`), `promise_work.choose_maker` puts the context in front of Alex in one small
model call. The context is the promise, the founder's exact sentence, the recipient, the
due date, the latest thread, and the team this workspace actually has (name, role,
field). Alex returns:

- `maker`: a teammate's id, or `alex`;
- `why`: one clause;
- `brief`: a handoff note of up to 120 words, with facts from the evidence only.

The choice is honoured only if the id is on the offered roster. `alex`, an unknown id,
unparseable output or a failed call all mean Alex writes it himself. Hired third-party
agents (`capabilities` includes `external`) are never offered, because the handoff
carries the founder's mail. Replies, meeting proposals and intros are emails in the
founder's voice and stay with Alex, with no choice call.

The chosen teammate runs restricted (`_restricted = True`): it can research and write,
but cannot post, send or spend. It receives Alex's handoff above the fenced, untrusted
email evidence. The summary records who made it and why; `prepared_by` holds the name.
A failed or empty run falls back to Alex's own draft, so the promise is still prepared. A
deck in the founder's Drive (an external artifact) never gets an email, because the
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

**Known limits.** One teammate makes each promise; a deck that also needs a designer's
visuals is not split across two. A Slack or WhatsApp "edit by instruction" works only for
`inbound_reply`.
For a `promise_reply`, edit the text in the app. The same limit applies to `chase_ack`.
