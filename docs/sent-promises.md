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
- **Nothing is sent.** Research keeps the same read-only toolset as other proactive work.
  The founder reviews and sends the prepared work.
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
