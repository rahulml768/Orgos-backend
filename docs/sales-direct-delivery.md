# Sales direct delivery

The workspace owner requested autonomous prospecting and removal of the Sales lead
email approval step. Zavorik's `companies.guardrails.sales_delivery` is enabled with its
connected Gmail sender and a limit of ten direct messages per UTC day. Other workspaces
default to approval. Pricing decisions, discounts, spending and other departments keep
their existing authority rules. LinkedIn and WhatsApp delivery need connected channels;
the tested connected channel is Gmail.

```json
{"sales_delivery":{"enabled":true,"sender_email":"CONNECTED_GMAIL_ADDRESS","max_daily_emails":10}}
```

Dana reviews the pipeline weekly, Jordan researches accounts and finds published contact
addresses, and Casey sends personalized first emails. A daily pass during local 08:00–20:00
finishes up to three saved prospects awaiting first contact. Stalled pipeline reviews
handle follow-ups; code imposes at least three days between unsolicited touches. Form
lead capture continues to use the existing durable enrollment worker.

Direct email creates no pending approval or outbound draft. Its unique delivery claim
and daily slot use existing `sales_events` indexes; sending claims are outside the webhook
worker's pending queue. Repeated and concurrent calls cannot send the same claimed
message twice. Failed or uncertain deliveries retain their result; uncertain attempts
require reconciliation with Sent mail and are not replayed automatically. Successful
delivery with a tracking failure is reported as sent with a tracking warning.

Before sending, the service rechecks the tenant's saved recipient, opt-out, address health,
closed lead status and selected connected mailbox. Follow-ups also read Gmail for replies
and delivery notices. Sales answers known questions directly; missing facts are held for
the owner. Opt-out stops subsequent email. Owner-only test fixtures are excluded from
autonomous prospecting and the global reply sweep.

## Verification, 5 October 2026

`scripts/live_sales_direct_loop.py` ran the actual installed Jordan and Casey, the actual
model, production database, and connected Gmail. It allowed sending only to the authorized
owner address. Run `8ec4b2d0d6` passed:

- One department play produced one sent message and an inbox receipt `1a10a805168346af`.
- A repeat attempt respected the follow-up cooldown and sent nothing.
- An actual self-email question was received and imported with its Gmail message id;
  the Sales reply decision and writer answered it directly. Answer inbox receipt:
  `1a10a80b712da251`; the inbound row was marked sent with no approval id.
- An actual opt-out self-email was received and processed. The saved lead became
  `do_not_contact=true`, and the next send was refused.
- No pending approval was created for the fixture. Fixtures were stopped and their
  delivery evidence retained.

The harness executes local application code with live external services. It does not
claim to test authenticated HTTP chat or to prove customer replies/conversions. The
real test also caught an overbroad product-claim check and a missing required field in
the test importer; both were corrected before the passing run.

Regression coverage includes concurrent delivery claims, mailbox failure, recipient
suppression, daily limits, reply deduplication, tracking failure, unknown prices, daily
prospect resumption and the existing Alex, Sales, department, model recovery and scheduling
tests: 461 passed. No schema migration is required.

Both Railway production deployments of `8adf60e` succeeded; `/health` and
`/health/renderer` returned 200 with the new version. The deployed heartbeat independently
created `SALES_PROSPECT_BACKLOG` at 05:32:58 UTC, before the local verification tick.
Dana selected Freshworks and left HubSpot as a competitor. Jordan found no usable public
Freshworks email, so the first-contact play was correctly blocked without sending. This
proves the autonomous pass runs; it does not establish delivery to a real customer.
