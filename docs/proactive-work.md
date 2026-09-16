# Prepared work from connected evidence

Apply `migrations/117_proactive_work.sql` before deploying this backend. The migration
adds a service-only, RLS-enabled queue and an atomic per-company claim function.
It does not alter live customer databases, enable mailbox reading, or send mail.

The existing heartbeat runs the new worker after mailbox filtering and memory ingest
(normally every 30 minutes). The initial mailbox read and manual proactive-review
endpoint also invoke it. Existing mailbox consent and `monitoring_enabled` apply.

Inputs are surfaced mail from the last seven days, including messages already shown
in a briefing, and recent actionable audit/research reports. The worker reads the
actual body/report and refreshes recent thread context before researching. It can
search workspace context and public documentation. Its agent has no write, send,
publish, approval, or delegation tools. Internal solutions are prepared automatically;
external execution remains a separate action under existing approval rules.

The worker stores the solution in the queue before publishing a deterministic document
and opening an Alex conversation. The chat contains the full solution, while other
channels carry a short summary. Mail-derived work is not broadcast to shared Slack
channels. A document registration/delivery failure retries the saved result rather
than asking the model to recreate it. No useful work means no notification.

Operational limits: one research job per company per tick, three new jobs per rolling
24 hours, three research attempts, five delivery attempts, and a 20-minute lease.
Expired research can retry safely because it cannot write through agent tools.
Email content fingerprints and report IDs suppress duplicate inputs. Similar but
nonidentical issues also rely on the agent checking existing work. Delivery is
best-effort: a process crash after an external channel accepts a message but before
the receipt is saved can cause that channel to receive a retry.

`GET /api/v1/proactive/work` exposes recent states for the authenticated active workspace.
`POST /api/v1/proactive/work/run` processes its queue without bypassing dedupe or limits.
States distinguish pending/researching, ready/delivering, delivered, ignored and failed.
Daily reviews receive saved-work receipts, so they can reference prepared solutions.

Validation: focused offline tests exercise persistence-before-delivery, delivery retries,
duplicate inputs, revoked consent, monitoring opt-out, stale lease fencing, tenant scope,
read-only capabilities, structured output, and report processing without Gmail.
Before production rollout, apply the migration in staging and verify competing claims,
lease expiry and a complete alert-to-document-to-chat run with the configured provider.
