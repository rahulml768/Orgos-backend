# Alex executive-assistant capabilities

**Implementation update:** booking checks, day planning, focus reservations,
personal reminders and saved watches are now implemented locally. See
[current behavior and activation](assistant-schedules.md). Migration 119 and a
backend restart are required for reminders/watches. The comparison below records
the baseline audit that motivated these changes; its gap list is historical.

Reviewed against https://toki.com/ on 2026-09-17. Toki advertises scheduling,
meeting coordination, focus planning, reminders/calls, conflict suggestions,
multi-calendar support, tasks, memory and conditional monitoring.
These are advertised capabilities, not an independently tested product comparison.

## Existing Alex implementation

| Area | Implemented surface |
| --- | --- |
| Meetings | `calendar(kind='schedule'/'propose'/'connection')`, Google Calendar sync, attendee coordination, held-time resolution, unavailability |
| Follow-through | Meeting preparation, meeting reminders, post-meeting follow-up, commitments, open questions, awaiting replies |
| Tasks and goals | Task creation/status/overview, OKRs, initiatives, team standup |
| Memory | Preferences, decisions, observations, conversation and timeline recall |
| Research | Web search, deep research, competitor/site analysis, forecasts and growth insights |
| Execution | Specialist/department delegation, workflows, deliverable writing, approved playbooks and integration actions |
| Proactivity | Daily/weekly reviews, inbox signals, restricted internal work and deliverables |

Tool definitions live in `app/agents/ceo/tools.py`; handlers and family routing
live in `app/agents/ceo/agent.py`. Availability depends on company configuration,
connections and the run's tool allowlist.

## Added in this change

- `calendar(kind='slots', duration_minutes=90, earliest=..., latest=...)`:
  inspect meeting or deep-work options using the existing working-week and
  availability services, without sending meeting proposals. Count is bounded
  to 1–10 and duration to 15–480 minutes.
- `calendar(kind='check', starts_at=..., ends_at=...)`: inspect conflicts for an
  exact interval, with explicit timezone offsets. Boundary-touching meetings do
  not overlap. Incomplete calendar data returns unknown availability rather
  than an unsupported claim that time is free.
- Both read actions are available to proactive reviews. Reserving time still
  uses the existing scheduling flow after a time has been agreed.
- Meeting preparation now carries the same English response contract as daily
  proactive reviews. Post-meeting nudges explicitly request English too.
  Interactive chat continues to use its existing language handling.

## Remaining gaps

This change does not implement phone-call escalation, public booking links,
iCloud/Outlook synchronization, arbitrary price/release monitoring, or automatic
rescheduling of an entire day. Those need separate provider and product work.
The calendar check reports busy intervals, not meeting identities or reasons.
Disconnected calendar results use the existing partial mirror and are tentative.

The reported live Hindi message was not inspected, so its exact producer and
the deployment's version remain unverified. These are local code changes;
deploy/restart the backend to activate them. No migration is required.

## Follow-up audit: similarity is not parity

The implementation has overlapping building blocks, but should not be described
as a Toki-equivalent scheduling experience. This is a source-code review against
public product documentation, not a live side-by-side usability test.

| Capability | Actual Alex behavior and remaining gap |
| --- | --- |
| Free-time lookup | Useful new read action. Returns options; does not prioritize tasks or reserve an entire day. |
| Conflict check | Useful exact-window read action. Does not automatically scan every new event, identify conflicting meeting titles, or notify with a rescheduling choice. |
| Booking | `_schedule_event` validates time/person sanity but does not itself require an availability check before creating a meeting. Adding an optional check tool does not enforce conflict prevention. |
| Calendar coverage | `busy_windows` queries one configured Google calendar ID, defaulting to primary. Not a union of work/personal accounts across providers. |
| Reminders | `MeetingReminderService` emails exactly one external guest 12–30 hours before a meeting, subject to scheduling autosend settings. This is not a general user-configurable reminder/snooze/recurrence tool. Meeting preparation is a separate founder-facing flow. |
| Meeting coordination | Stateful email proposal/reply/booking flow exists; that does not demonstrate multi-attendee availability negotiation parity. |
| Proactivity | Business reviews and internal work exist; these do not provide a user-created conditional watch with its own lifecycle. |

### Reliability issues to address before stronger claims

- `AvailabilityService.open_slots` passes the supplied timestamp's clock portion
  into working-week generation without converting it to the company's timezone.
  Different-offset timestamps therefore need dedicated regression coverage and
  normalization before claiming robust cross-timezone suggestions.
- Its mirror fallback reads rows whose start falls within the requested range.
  Events that start earlier and continue into the range can be missed. The
  fallback is marked partial, but is not a complete overlap scan.
- The new unit tests cover exact-window overlap boundaries, unknown availability,
  family expansion and language contracts. They do not demonstrate live natural
  language routing, booking correctness or end-to-end product parity.

### Recommended next work, in order

1. Enforce a fresh conflict check in booking, with explicit user handling for an
   intended overlap; fix timezone and mirror overlap behavior.
2. Extend calendar actions with an agenda/day plan combining real meetings,
   task priorities and estimated durations. Unplaced tasks remain visible.
3. Add focus reservation on top of the existing event writer, with a fresh
   availability check and no attendees; avoid a duplicate scheduling subsystem.
4. Add personal reminders with persisted due times, recurrence, snooze/cancel,
   delivery retries and duplicate suppression.
5. Add conflict alerts with alternative times and an accepted rescheduling action.
6. Add bounded watches: source, condition, check cadence, expiry, last result and
   deduplicated notification. Reuse research and proactive delivery infrastructure.

Public booking links, multi-provider calendars and phone escalation remain larger
follow-on integrations. More tool names alone would not deliver these behaviors.

Sources: [AI scheduling](https://toki.com/features/ai-scheduling),
[conflicts](https://toki.com/features/conflict-resolution),
[triggers](https://toki.com/features/triggers).
Toki's conflict documentation says the user chooses whether to accept an
alternative; it does not claim unconditional automatic rescheduling. Its trigger
documentation describes daily morning updates, not a guaranteed instant alert.
