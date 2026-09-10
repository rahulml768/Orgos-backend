# Jordan to Casey sales flow

Jordan researches leads, qualifies them and finds verified contacts. Casey writes
and configures the initial email and follow-ups. The existing heartbeat now runs
sales events and automatic email delivery every 30 minutes.

Apply `migrations/116_sales_automation.sql` before deploying the backend. This
adds workspace settings and a durable queue with one sequence per lead. Existing
workspaces remain disabled until configured. No real mailbox is changed by the migration.

Connect the intended Gmail account in Integrations. For this request the intended
sending address is `rahulmittal.768@gmail.com`; it is not a lead recipient and is
not hardcoded as another workspace's sender. Its integration must expose the
address in `config.addresses`. Both email search and sending must be available.

Ask Casey to prepare the messages using the company's actual offer and enable
automatic outreach from that address. Casey has `sales_automation_status` and
`configure_sales_automation` tools. Jordan continues to own lead generation only.
The same configuration is available through authenticated
`GET /api/v1/leads/automation/settings` and `PUT /api/v1/leads/automation/settings`.
Use the API prefix configured by the deployment if different.

Example PUT payload (replace the message copy with the company's actual offer):

```json
{
  "enabled": true,
  "provider": "gmail",
  "sender_email": "rahulmittal.768@gmail.com",
  "sources": ["form", "manual", "social"],
  "include_qualified": true,
  "steps": [
    {"delay_days": 0, "subject": "Hello {first_name}", "body": "Hi {first_name},\n\nWould you like to discuss how we could help {company_name}?\n\nReply if you would prefer no further emails.\nRahul"},
    {"delay_days": 3, "subject": "A quick follow-up", "body": "Hi {first_name},\n\nWhat is the main problem your team is trying to solve right now? That would help me understand whether we can be useful.\n\nReply if you would prefer no further emails.\nRahul"},
    {"delay_days": 4, "subject": "Closing the loop", "body": "Hi {first_name},\n\nI'll leave this here. If you would like to discuss it later, you can reply to this email.\n\nRahul"}
  ]
}
```

Delays are measured from the previous successful send: this example sends around
days 0, 3 and 7. Missed ticks do not send multiple overdue messages together.
Each lead keeps a snapshot of its messages and sending account. Editing copy
affects new enrollments. Switching campaigns holds existing pending enrollments
for review. Disable with `{"enabled": false}` to pause Gmail sends.

New inbound leads captured after activation are eligible. Previously qualified,
verified contacts are eligible when `include_qualified` is enabled. Resubmission
does not restart a sequence. Unverified researched leads, invalid addresses,
opt-outs and closed deals are excluded. Each tick handles up to 25 due leads per
workspace; it does not guarantee Gmail delivery or inbox placement.

Before every Gmail send, Casey's automation checks that mailbox for messages from
the lead or delivery notices. Any match stops the sequence for review. Read errors
pause sending. Identifiable replies join the sales conversation; explicit opt-outs
set do-not-contact and delivery failures mark the address undeliverable.
Sending success advances the lead to contacted and records the outgoing message.
The mailbox query uses Google's documented
[Gmail search operators](https://support.google.com/mail/answer/7190?hl=en) and
[epoch-second date filtering](https://developers.google.com/workspace/gmail/api/guides/filtering).

If a send times out or a process dies during delivery, the enrollment moves to
`needs_review`; it is not retried blindly. Inspect Sent mail and the enrollment
before any manual recovery. Delivery and database updates cannot be one transaction.

Instantly, Lemlist, Reply.io and Apollo remain supported via `provider`,
`campaign_id` and `campaign_ready: true`. For those providers, message steps,
timing and stopping on reply must already be configured in the provider campaign.
Disabling Orgos enrollment does not pause people already enrolled there.

Validation is offline using mocked database and email integrations:
`python -m pytest tests/test_sales_automation.py tests/test_sales_events.py
tests/test_sales_readiness.py tests/test_sales_conversations.py
tests/test_lead_pipeline.py -m "not integration and not llm" -p no:cacheprovider`.
