# Alex planning, reminders and watches

## Activation

Apply `migrations/119_assistant_schedules.sql` after the existing migrations,
then restart the backend. The migration adds a service-only schedule table and
three RPCs. It does not modify existing mail or calendar records.

The migration has not been applied to a live database in this implementation
session. No local PostgreSQL server was available for transactional integration
tests. Python regression tests use mocked calendar, search, model and DB clients;
live model routing and provider behavior still need a connected staging smoke test.

## Chat capabilities

- `plan_day(date, estimates?)`: draft a day using real open company tasks,
  deadlines, priorities, working hours and busy intervals. Missing duration
  estimates use a labelled 30 minutes. Tasks that do not fit stay visible.
  It does not book or assume every company task belongs to the founder.
- `calendar(kind='slots', ...)`: find meeting/focus options. Personal lookup
  can find time today without inheriting interview lead time. Working hours still
  apply. Date-only bounds use the working timezone; explicit offsets are converted.
- `calendar(kind='check', starts_at, ends_at)`: read an exact interval's conflicts.
- `reserve_focus_time(title, starts_at, duration_minutes)`: reserve a private
  calendar block after a verified free-time check. No attendees or invitations.
- `personal_reminder(action='create'|'list'|'snooze'|'cancel', ...)`: reminders
  with timezone-aware due times, once/daily/weekly recurrence, cancellation and
  snooze. Recurrence requires an IANA timezone and preserves the local wall hour
  across DST. Snooze does not shift the recurring anchor. List responses paginate.
- `watch_condition(action='create'|'list'|'cancel', ...)`: save a query, condition,
  public source domain, interval (6–168 hours), and expiry within 90 days.
  Search uses the existing Tavily integration; evidence evaluation uses the
  configured model without giving it action tools. A verdict must cite a returned
  source URL and quote its actual snippet. Missing/stale/ambiguous evidence retries
  as unknown rather than claiming the condition is false.

Example requests: "Plan tomorrow; task X needs 90 minutes", "Protect this free
hour for writing", "Remind me tomorrow at 5pm, Asia/Kolkata", "Snooze reminder X
until 6pm", "Watch example.com's release announcement daily until October 1".

## Booking behavior

Direct booking now checks the full requested duration against availability before
writing. An occupied or unreadable diary requires the founder's explicit decision;
`availability_confirmed` is separate from confirming unusual hours. A tool cannot
self-confirm after a refusal in the same turn. Focus blocks never override busy
or unknown availability. A fresh provider check is not an atomic provider-side
reservation: another client can still book between the check and write.

Calendar mirror fallback includes events starting before the window and skips
cancelled/draft/paused/non-event rows. It remains explicitly partial. A missing or
malformed Google free/busy response is treated as a failure, not an empty diary.

## Delivery and reliability

Reminder and watch workers run separately, polling every 60 seconds. Slow research
does not hold up the reminder queue. Due reminders arrive on a subsequent poll;
this is not a guaranteed precise alarm, and downtime/backlog can delay delivery.

Delivery is **in-app only**, in Alex's existing inbox/briefing feed. There is no
phone call, device push, email or shared Slack broadcast. Reminder/watch rows do
not replace the dashboard's morning-briefing headline. List tools show status and
last errors. Failed items stop after five failures rather than spending forever.

PostgreSQL serializes creation per company to deduplicate identical active
requests and enforce active limits (100 reminders / 20 watches). Workers claim
rows with expiring leases. Delivery and advancing the due time happen in one
transaction, guarded by company, status and lease token. Cancelling or snoozing
invalidates the lease, so an old worker cannot publish its stale result. Missed
recurrences are skipped instead of generating a burst of catch-up notifications.
Watches notify only when a condition transitions to true; a continuing true
condition does not notify on every poll. Unknown results do not reset that state.

## Remaining scope

These changes do not add multi-provider calendars, public booking links,
automatic calendar-wide conflict alerts, or automatic rescheduling. Watches are
periodic public-web research with evidence checks, not a guaranteed real-time
price feed. A watch for an exact price needs a trustworthy current source.
