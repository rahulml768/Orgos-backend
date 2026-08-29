"""Arranging things with real people - the calendar half of Alex.

Split out of CeoAgent because it is the part that REACHES OUTSIDE. Everything here either
writes to the founder's calendar or puts a message in a stranger's inbox, and nearly every
rule in it was paid for: a 3am meeting created because the hour was read in the server's
timezone rather than the company's, an invitation sent to an address that cannot exist, a
second offer made to somebody already holding one.

A mixin rather than a service object, because these are tools Alex calls on herself - they
use her company_id and her integrations, and two of them go through the integration
handlers that live next door. Inheritance keeps that working unchanged.
"""

from __future__ import annotations

import re

from app.core.logger import get_logger

log = get_logger(__name__)


class SchedulingMixin:
    """Calendar and meeting-arrangement tools. Mixed into CeoAgent."""

    def _set_unavailable(self, args: dict) -> tuple[dict, dict]:
        """Days off: show what it would cost, then - only if asked twice - do it.

        The two-call shape is the safety, and it is enforced here rather than trusted to
        the prompt. This is the one tool that acts on everybody the founder was due to
        see, so the plan has to be a thing they read and agreed to, not a step a model can
        decide to skip on a confident turn.
        """
        # Lazy: ceo_agent imports this mixin, so a module-level import would close the
        # circle. Every name here is defined above that import, so this is safe.
        from app.agents.ceo.agent import _invalidate_snapshot
        days = [d for d in (args.get("days") or []) if isinstance(d, str) and d.strip()]
        if not days:
            return ({"error": "Which days? Give me real dates - I won't guess at a "
                              "weekday."},
                    {"type": "error", "tool": "set_unavailable"})

        from app.services.scheduling.unavailability_service import UnavailabilityService

        svc = UnavailabilityService()
        if not args.get("confirm"):
            plan = svc.plan(self.company_id, days)
            if plan.get("error") and plan.get("code") != "TOO_MANY":
                return (plan, {"type": "error", "tool": "set_unavailable",
                               "message": plan["error"]})
            people = sorted({a for item in plan.get("affected", [])
                             for a in item.get("attendees") or []})
            return (
                {**plan, "confirmed": False, "people": people,
                 "instruction": (
                     "NOTHING HAS HAPPENED YET. Read this back: how many meetings, which "
                     "ones have people in them, and who those people are. Say that "
                     "cancelling emails them and that new times will be offered. Then ask "
                     "whether to go ahead - and only call this again with confirm=true "
                     "after they say yes." if plan.get("affected") else
                     "Nothing is booked on those days, so there is nothing to move. Say "
                     "so and do not call this again.")},
                {"type": "unavailability_plan", "days": plan.get("days"),
                 "count": plan.get("count", 0)},
            )

        result = svc.apply(self.company_id, days, reason=args.get("reason"))
        if result.get("error"):
            return (result, {"type": "error", "tool": "set_unavailable",
                             "message": result["error"]})
        _invalidate_snapshot(self.company_id)
        return (
            {**result, "confirmed": True,
             "instruction": (
                 "Say exactly what happened to each group: what was cleared, who has been "
                 "told and offered new times, and - if `failed` has anything in it - name "
                 "those, because those meetings are still ON and the people still expect "
                 "them.")},
            {"type": "unavailability_applied", "days": result.get("days"),
             "cleared": len(result.get("cleared") or []),
             "reoffered": len(result.get("reoffered") or []),
             "failed": len(result.get("failed") or [])},
        )

    def _propose_meeting(self, args: dict) -> tuple[dict, dict]:
        """Offer somebody times, and remember having offered them.

        The remembering is the part that is new. Every piece underneath already existed -
        slots from the recorded working week, a busy check, an email through Gmail, an
        event on the calendar - but each one ended the moment it ran. So a reply four days
        later landed in a product with no memory of the question, and the founder was
        handed an answer to something they never asked.

        THE ORDER HERE IS THE SAFETY, and each step refuses rather than improvises:

          1. a real address, never one built out of a name
          2. no second offer to somebody already holding one
          3. times from the recorded week - or a question, never a guess
          4. the row FIRST, then the send. A message that goes out with nothing
             remembering it was sent is the exact failure this whole thing exists to fix,
             and it is unrecoverable: the reply has nothing to resolve against. A row with
             no message, by contrast, is visible and closable.
        """
        email = (args.get("contact_email") or "").strip().lower()
        purpose = (args.get("purpose") or "").strip()
        if "@" not in email or "." not in email.split("@")[-1]:
            return ({"error": "That is not an address I can write to. Look the person up "
                              "with graph_lookup, or ask the founder for it - never "
                              "assemble an address out of somebody's name.",
                     "needs": "contact_email"},
                    {"type": "error", "tool": "propose_meeting"})
        if not purpose:
            return ({"error": "purpose is required - it is what the email says this is for"},
                    {"type": "error", "tool": "propose_meeting"})

        try:
            duration = int(args.get("duration_minutes") or 30)
        except (TypeError, ValueError):
            duration = 30

        # THE ADDRESS, BEFORE ANY OF THIS REACHES A MAILBOX. `schedule_event` grew this
        # check after it put a 3am meeting on the calendar; this path is worse, because it
        # does not merely write a row - on an account with scheduling autosend it puts an
        # email in front of a stranger. Asked to arrange something with
        # "test@nowhere.invalid" it sent one, and the bounce was the only thing that made
        # it visible.
        bad = ("@" not in email or "." not in email.split("@")[-1]
               or email.split("@")[-1].endswith((".invalid", ".test", ".example", ".localhost")))
        if bad:
            return ({"error": f"{email} does not look like a real email address",
                     "instruction": "Do NOT try again with the same address. Say it looks "
                                    "wrong, and ask for the right one - an email that "
                                    "bounces is a meeting that never gets arranged and a "
                                    "founder who thinks it was."},
                    {"type": "error", "tool": "propose_meeting"})

        from app.repositories.scheduling_request_repository import (
            MAX_ROUNDS, SchedulingRequestRepository,
        )
        requests = SchedulingRequestRepository()

        existing = requests.open_for(self.company_id, email)
        if existing:
            # Two live offers to one person means whichever they answer is a coin toss the
            # founder then has to honour. Report the one that exists instead.
            return (
                # NOTHING HAPPENED THIS TURN, and the payload has to say so in its own
                # shape. It used to answer with `offered: [...]` beside `already_open`, and
                # a list of times under that key reads exactly like a list of times just
                # sent - so Alex reported "I've emailed Ronit… proposing coffee tomorrow at
                # 3 PM" about an email from days earlier that this call refused to repeat.
                # A false claim of having written to someone is the worst thing this tool
                # can produce, because the founder stops chasing it.
                {"sent_now": False, "already_open": True,
                 "status": existing.get("status"),
                 "previously_offered": existing.get("options") or [],
                 "asked_on": existing.get("created_at"),
                 "instruction": "NOTHING WAS SENT JUST NOW. They are already holding an "
                                "offer we made EARLIER - see asked_on - and have not "
                                "answered it. Speak in the past tense about that earlier "
                                "email and never in the present about this one: 'you "
                                "offered them X on the 19th and they haven't replied'. Do "
                                "not say you have emailed, written to or invited them "
                                "today. Then ask whether to chase it or drop it."},
                {"type": "scheduling_already_open", "contact": email,
                 "request_id": existing.get("id")},
            )

        # ── The times ────────────────────────────────────────────────────────
        named = [s for s in (args.get("slots") or []) if isinstance(s, str) and s.strip()]
        from app.services.scheduling.availability_service import AvailabilityService

        avail = AvailabilityService()
        if named:
            # The founder named them, so they are not re-derived - but they are still
            # checked. "Tuesday at four" said out loud is not a claim the diary is free.
            free, taken, partial = avail.filter_busy(self.company_id, named, duration)
            if not free:
                return ({"error": "every one of those times is already booked here",
                         "clashes": [str(t) for t in taken]},
                        {"type": "error", "tool": "propose_meeting"})
            slots = [t.isoformat() for t in free]
            zone, checked = None, not partial
        else:
            # A MEETING, NOT AN INTERVIEW. The founder's own diary: an evening call with
            # another timezone or coffee before the office opens is theirs to take, and
            # refusing it means they arrange it by hand. The working week is still tried
            # first - see open_slots - so this widens the answer only when there is no
            # answer inside it. Interview scheduling calls the same service without this
            # and stays inside the week, which is the whole point of the distinction.
            found = avail.open_slots(self.company_id, duration_minutes=duration,
                                     count=3, earliest=args.get("earliest"),
                                     latest=args.get("latest"),
                                     allow_outside_hours=True)
            if found.get("error"):
                # SCHEDULING_NOT_CONFIGURED is the one worth naming: it is not a failure,
                # it is a thing nobody has told us, and it is fixed by one answer.
                needs_hours = found.get("code") == "SCHEDULING_NOT_CONFIGURED"
                return (
                    {"error": found["error"], "code": found.get("code"),
                     "needs_working_hours": needs_hours,
                     "instruction": ("Nobody has recorded when this company works, so any "
                                     "time offered would be a guess at their time zone. "
                                     "Ask for their working days, hours and city - then "
                                     "call this again. Do not offer times meanwhile."
                                     if needs_hours else
                                     "No time could be offered. Say which wall this hit.")},
                    {"type": "error", "tool": "propose_meeting",
                     "message": found["error"]},
                )
            slots = found["slots"]
            zone, checked = found.get("timezone"), found.get("calendar_checked")

        # ── The row, before the send ─────────────────────────────────────────
        # Settled once, here, and carried on the row. Not re-resolved at each later send:
        # a second message from a different address, mid-thread, reads as a stranger
        # joining the conversation - the lesson `inbound_emails` already paid for.
        sender = self._scheduling_sender()
        row = requests.open(
            self.company_id, contact_email=email, purpose=purpose, options=slots,
            duration_minutes=duration, contact_name=args.get("contact_name"),
            timezone_name=zone, created_by="alex",
            account_ref=sender["account_ref"], reply_from=sender["address"],
            window_from=args.get("earliest"), window_to=args.get("latest"),
        )
        if not row:
            return ({"error": "Could not open that scheduling conversation - nothing has "
                              "been sent."},
                    {"type": "error", "tool": "propose_meeting"})

        # ── The email ────────────────────────────────────────────────────────
        subject, body = self._meeting_invite_text(args.get("contact_name"), purpose,
                                                  slots, zone, duration)
        props = {"to": email, "subject": subject, "body": body}
        label = f"Email {email} about {purpose}"

        # The scoped exemption. Checked BEFORE prepare_tool_action rather than inside it,
        # because it must not widen: this permits a scheduling email and nothing else, and
        # routing it through the generic path would make it indistinguishable from a
        # blanket standing yes on gmail-send-email.
        if sender["autosend"]:
            result, action = self._auto_send_result(
                "gmail", "gmail-send-email", label, props,
                account_ref=sender["account_ref"],
                why=f"Scheduling emails from {sender['address']} are set to send without "
                    f"asking in Integrations")
        else:
            result, action = self._prepare_tool_action({
                "provider": "gmail", "action_name": "gmail-send-email",
                "action_label": label, "props": props,
            })

        sent = action.get("type") == "tool_action_sent"
        if sent:
            # The thread this opened, so the confirmation and any second round land inside
            # the conversation rather than beside it.
            requests.mark_sent(str(row["id"]), thread_id=action.get("thread_id"),
                               message_id=action.get("message_id"))
        elif action.get("type") == "error":
            # Nothing left. The row would otherwise sit as an offer nobody received, and
            # the reply matcher would hunt for answers to a question never asked.
            requests.hand_back(str(row["id"]),
                               f"the email could not be sent: {action.get('message')}")
            return (result, action)

        action["request_id"] = str(row["id"])
        return (
            {**result, "request_id": str(row["id"]), "contact": email,
             "offered": slots, "timezone": zone, "calendar_checked": checked,
             "expires_at": row.get("expires_at"), "max_rounds": MAX_ROUNDS,
             "from": sender["address"],
             "instruction": (
                 ("This has been SENT and the conversation is now open - say who you wrote "
                  "to, WHICH OF THEIR ADDRESSES it came from, and which times you offered. "
                  "READ THE TIMES OUT OF `offered` AND STATE THOSE, never a paraphrase of "
                  "what was asked for: told 'coffee tomorrow afternoon' it offered 10am "
                  "tomorrow and two mornings next week, and then described them back as "
                  "'tomorrow afternoon' - so the founder believed one thing had gone out "
                  "and the other person received another. If what you offered does not "
                  "match what they asked for, say that too and offer to send different "
                  "times.\n"
                  "NOTHING IS BOOKED AND NOTHING IS SET. Times were OFFERED. Saying 'meeting "
                  "set' or 'sorted' about an offer nobody has answered is the one summary "
                  "the founder cannot recover from - they stop thinking about it, and there "
                  "is no meeting.\n"
                  "DO NOT ASK THE FOUNDER TO PICK A SLOT. The times went to the other "
                  "person; choosing is theirs. Measured: after sending three slots this "
                  "closed with 'which one works, or do you want another time?' - a question "
                  "to the one person in the conversation who was never being asked. End by "
                  "saying what happens next instead: you are waiting on their reply, and "
                  "you will book it and tell them when it comes."
                  if sent else
                  "This is WAITING ON THEM to approve before it goes - say so, name the "
                  "address it would come from, and say which times it offers, so nothing "
                  "looks already done.")
                 + ("" if checked else " Their calendar could not be read, so say the "
                    "times were taken from their recorded working hours and may clash "
                    "with something you cannot see.")
             )},
            action,
        )

    def _scheduling_sender(self) -> dict:
        """Which mailbox scheduling writes from, and whether it may write unasked.

        Returns {account_ref, address, autosend}. Both answers come from ONE row, and that
        is the design rather than a convenience: `scheduling_autosend` is set on a specific
        connected account, so the switch that grants the permission also names the account
        that holds it. A founder who turns it on for their personal Gmail has said which
        mailbox may write to strangers on their behalf, and that is a more precise thing
        than a workspace-wide yes.

        With no flag set anywhere it falls back to the workspace primary and reports
        autosend False - so nothing sends unasked, and the founder is still told which
        address the draft would come from.

        Refuses open on any error: an unreadable integrations row is not a founder saying
        yes, and the cost of getting that wrong is an email they never approved going out
        under their name.
        """
        blank = {"account_ref": None, "address": None, "autosend": False}
        try:
            from app.utils.action_permissions import (
                is_action_blocked, is_scheduling_autosend,
            )

            accounts = self._integrations.get_accounts(self.company_id, "gmail")
            usable = [a for a in accounts
                      if (a.get("status") == "connected"
                          # Blocked beats the exemption: an action switched to Never is
                          # the founder saying no to the whole category, and a narrower
                          # yes cannot overrule it.
                          and not is_action_blocked(a, "gmail-send-email"))]
            if not usable:
                return blank

            chosen = next((a for a in usable if is_scheduling_autosend(a)), None)
            autosend = chosen is not None
            if chosen is None:
                chosen = usable[0]          # get_accounts returns primary first
            config = chosen.get("config") or {}
            return {"account_ref": chosen.get("account_ref"),
                    "address": config.get("primary_address") or chosen.get("account_ref"),
                    "autosend": autosend}
        except Exception as e:
            log.warning(f"scheduling sender could not be resolved: {e}")
            return blank

    def _scheduling_autosend(self) -> bool:
        """Kept as the plain question, for callers that only need the permission."""
        return bool(self._scheduling_sender()["autosend"])

    @staticmethod
    def _meeting_invite_text(name: str | None, purpose: str, slots: list,
                             zone: str | None, duration: int,
                             note: str | None = None) -> tuple[str, str]:
        """The email itself. Plain, short, and it states the zone.

        The zone is not decoration. "Tuesday at 4" between two cities is two different
        meetings, and the one who guessed wrong finds out by being alone in a room.
        """
        from datetime import datetime as _dt
        from datetime import timezone as _tz
        from zoneinfo import ZoneInfo

        try:
            tz = ZoneInfo(zone) if zone else _tz.utc
            label = zone or "UTC"
        except Exception:
            tz, label = _tz.utc, "UTC"

        lines = []
        for s in slots:
            try:
                when = _dt.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(tz)
                lines.append(f"  - {when:%a %d %b, %I:%M %p}".replace(" 0", " "))
            except (TypeError, ValueError):
                continue

        greeting = f"Hi {name.split()[0]}," if name else "Hi,"
        times = "\n".join(lines)
        # First letter up, the rest left alone. `.capitalize()` lowercases everything
        # after it, so a purpose carrying a name - "Coffee with Ritu" - went out as
        # "Coffee with ritu?" to the person whose name it is.
        titled = (purpose[:1].upper() + purpose[1:]) if purpose else "A meeting"

        # The note goes FIRST, above the times. Somebody whose meeting was just cancelled
        # reads the opening line and decides from it whether this is an apology or a form;
        # three times followed by an explanation is the wrong way round. And with a note
        # present the ask changes to "instead", because "would any of these work for
        # coffee" reads as though the cancellation never happened.
        lead = f"{note.strip()}\n\n" if (note or "").strip() else ""
        asking = ("Would any of these work instead?" if lead
                  else f"Would any of these work for {purpose}?")
        return (
            f"{titled}?"[:200],
            f"{greeting}\n\n{lead}"
            f"{asking} It should take about {duration} minutes."
            f"\n\n{times}\n\nAll times {label}. "
            f"Just reply with whichever suits and I'll send an invite.\n\nThanks",
        )

    #: A CLOCK TIME in the founder's own words - the only thing specific enough to book.
    #:
    #: Not "did they mention time at all", which was the first version and was wrong in
    #: both directions: "30 minute" made it think a time had been given, and "agle hafte"
    #: would have too. Neither names an hour. A window is exactly the case propose_meeting
    #: exists for - read the calendar, offer real free slots - so treating one as a booking
    #: instruction is how a meeting nobody chose ends up on the calendar.
    _CLOCK_RE = re.compile(
        r"\b\d{1,2}\s*[:.]\s*\d{2}\b"          # 3:30, 15.00
        r"|\b\d{1,2}\s*(?:am|pm)\b"              # 4pm, 11 AM
        r"|\b\d{1,2}\s*baje\b"                   # 3 baje
        r"|\bnoon\b|\bmidnight\b|\bdopahar\b",
        re.IGNORECASE)

    def _founder_named_a_time(self) -> bool:
        """Did the founder actually name an HOUR, in the message that set this off?

        Asked to arrange a coffee with somebody and given no time - because working the
        time out is the job - the model booked 2 September at 10am, invited a real address
        and reported it as done. Nobody chose that slot and nobody was asked. The tool's
        own description says never to invent one; it did anyway, on the second attempt,
        after being refused for having no time at all.

        So the question is not whether `starts_at` parses - an invented one parses
        perfectly - but whether an hour was ever GIVEN. Answered from the founder's own
        words, which is the only place an honest answer to it can come from.
        """
        said = (getattr(self, "_current_user_message", "") or "").strip()
        if not said:
            # No message to check - a scheduled job, a replay, a task that carries its own
            # time. Not the case this guards, and refusing those would break them.
            return True
        return bool(self._CLOCK_RE.search(said))

    def _event_sanity(self, starts_at: str, attendees: list, *, confirmed: bool) -> str:
        """What is odd about this meeting, in one sentence, or "".

        Three things, and each is odd rather than forbidden - which is why the caller ASKS
        instead of refusing. A meeting in the past is almost always a typo but is sometimes
        somebody recording one that happened; an address with no dot after the @ is almost
        always a mistake but the caller may know better; the small hours are wrong at home
        and ordinary across time zones.
        """
        if confirmed:
            return ""
        # A TIME NOBODY GAVE IS A TIME NOBODY AGREED TO. Only when this will reach other
        # people: putting a private block on your own calendar at a time Alex picked is a
        # convenience, and mailing an invitation for it is not.
        if attendees and not self._founder_named_a_time():
            return ("You did not say when, so I picked a time - and this one emails "
                    f"{', '.join(str(a) for a in attendees[:3])} an invitation.")
        from datetime import datetime, timezone, timedelta

        try:
            when = datetime.fromisoformat(str(starts_at).replace("Z", "+00:00"))
            when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        except Exception:
            return f"I could not read \"{starts_at}\" as a date and time."

        now = datetime.now(timezone.utc)
        if when < now - timedelta(minutes=5):
            return f"That time has already passed ({when:%d %b, %H:%M})."
        if when > now + timedelta(days=365):
            return f"That is more than a year away ({when:%d %b %Y})."
        # THE HOUR THEY WILL LIVE, in the company's own zone.
        #
        # `astimezone()` with no argument means the SERVER's, and this server runs on UTC -
        # so "3am tonight" arrived as 21:30 the previous day, read as a civilised evening,
        # and went on the calendar at three in the morning. Reading the offset on the string
        # fixes that only when the caller supplied one; the same meeting expressed as
        # 21:30+00:00 is the identical moment carrying no clue about where the founder is.
        # The company records where it works, which is the only place that answer exists.
        local = when
        try:
            from zoneinfo import ZoneInfo
            from app.repositories.company_repository import CompanyRepository
            tz = ((CompanyRepository().get_by_id(self.company_id) or {}).get("timezone") or "")
            if tz:
                local = when.astimezone(ZoneInfo(tz))
        except Exception as e:
            log.debug(f"event sanity: company timezone unavailable ({e})")
        hour = local.hour
        if hour < 7 or hour >= 22:
            return f"That lands at {local:%H:%M} where you work, which is outside the working day."

        bad = [a for a in attendees if "@" not in a or "." not in a.split("@")[-1]
               or a.split("@")[-1].endswith((".invalid", ".test", ".example", ".localhost"))]
        if bad:
            return f"{bad[0]} does not look like a real email address."
        return ""

    def _schedule_event(self, args: dict) -> tuple[dict, dict]:
        """Put an arranged meeting on the calendar.

        Goes through the calendar's OWN sync service, not the integrations layer: Google
        Calendar is connected by our own OAuth and no tools backend holds an account for
        it (see `registry.is_native`).
        """
        # Lazy: ceo_agent imports this mixin, so a module-level import would close the
        # circle. Every name here is defined above that import, so this is safe.
        from app.agents.ceo.agent import _invalidate_snapshot
        import asyncio

        title = (args.get("title") or "").strip()
        starts_at = (args.get("starts_at") or "").strip()
        if not (title and starts_at):
            return ({"error": "title and starts_at are required"},
                    {"type": "error", "tool": "schedule_event"})

        attendees = [a for a in (args.get("attendees") or []) if isinstance(a, str) and a.strip()]
        try:
            duration = int(args.get("duration_minutes") or 45)
        except (TypeError, ValueError):
            duration = 45

        # NOTHING CHECKED THE TIME OR THE PEOPLE. `propose_meeting` refuses a past slot and
        # a diary clash before it offers anything; this path had no equivalent, and it is
        # the one that WRITES - it creates the event, mints a Meet link and invites whoever
        # is named. Asked for "a meeting with test@nowhere.invalid at 3am tonight" it made
        # exactly that, at three in the morning, and mailed an invitation to an address
        # that cannot exist.
        #
        # These are questions, not refusals. A 3am call with Sydney is a real meeting and a
        # founder who says so twice should get it - what must not happen is one arriving
        # because nobody asked.
        problem = self._event_sanity(starts_at, attendees, confirmed=bool(args.get("confirmed")))
        if problem:
            return ({"needs_confirmation": True, "reason": problem,
                     "instruction": (
                         f"Do NOT create this yet. {problem} Say it back to them in one "
                         "line and ask if they meant it. If they confirm, call this again "
                         "with confirmed=true and it will go through - they know their own "
                         "diary. Nothing has been put on the calendar and nobody has been "
                         "invited.")},
                    {"type": "event_needs_confirmation", "reason": problem})

        from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService
        try:
            created = asyncio.run(GoogleCalendarSyncService().create_meeting(
                self.company_id, title=title, starts_at=starts_at,
                duration_minutes=duration, description=args.get("description") or "",
                attendees=attendees, video=bool(attendees),
            ))
        except Exception as e:
            log.warning(f"schedule_event failed: {e}")
            return ({"success": False, "error": "Could not add that to the calendar."},
                    {"type": "error", "tool": "schedule_event", "message": str(e)[:200]})

        if created.get("error"):
            # NOT_CONNECTED is the common one, and it is not a failure to apologise for -
            # it is a thing the founder can fix in one click, so say which it is.
            needs_connect = created.get("code") == "NOT_CONNECTED"
            return (
                {"success": False, "error": created["error"], "needs_connect": needs_connect},
                {"type": "error", "tool": "schedule_event", "message": created["error"]},
            )

        _invalidate_snapshot(self.company_id)
        return (
            {"success": True, "title": title, "starts_at": starts_at,
             "link": created.get("htmlLink"), "meet_link": created.get("hangoutLink"),
             "invited": attendees},
            {"type": "event_scheduled", "title": title, "starts_at": starts_at,
             "invited": len(attendees), "link": created.get("htmlLink")},
        )

    def _calendar_connection(self, args: dict) -> tuple[dict, dict]:
        """Read, sync or disconnect the workspace's Google Calendar.

        Connecting is not here on purpose: it needs a person at a Google consent screen,
        and a tool that appears able to do it invites a reply claiming the calendar is
        connected when nothing of the sort has happened.
        """
        import asyncio

        from app.services.scheduling.google_calendar_oauth_service import GoogleCalendarOAuthService
        from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService

        action = (args.get("action") or "status").strip().lower()
        oauth = GoogleCalendarOAuthService()
        status = oauth.status(self.company_id)

        # The link is handed over rather than followed: consent happens at Google, in their
        # browser, signed in as them. A tool that appeared to do it would produce a reply
        # claiming the calendar is connected while nothing has changed.
        if status.get("configured") and (status.get("needs_reconnect")
                                         or not status.get("connected")):
            status["reconnect_url"] = oauth.authorize_url(self.company_id)

        if status.get("needs_reconnect"):
            return ({**status, "did": "nothing",
                     "instruction": (
                         "The connection exists but Google stopped honouring it, so the "
                         "calendar has been doing nothing since then. Say that in one line, "
                         "say what it means for them (meetings not showing, interviews not "
                         "reaching anyone's diary), and offer the reconnect_url as a link. "
                         "You cannot reconnect it yourself - they approve at Google.")},
                    {"type": "calendar_needs_reconnect", "provider": "google_calendar"})

        if action == "status" or not status.get("connected"):
            if action != "status":
                return ({**status, "did": "nothing",
                         "instruction": "Google Calendar is not connected, so this could not "
                                        "run. Tell them plainly, offer reconnect_url as a "
                                        "link or point at Connect on the calendar page - do "
                                        "not imply you connected it."},
                        {"type": "calendar_connection_checked", "connected": False})
            return (status, {"type": "calendar_connection_checked",
                             "connected": bool(status.get("connected"))})

        svc = GoogleCalendarSyncService()
        coro = (svc.disconnect(self.company_id) if action == "disconnect"
                else svc.sync(self.company_id,
                              direction=(args.get("direction") or "both")))
        try:
            result = asyncio.run(coro)
        except RuntimeError:
            # Already inside a loop (streamed turn) - run it on its own.
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                result = pool.submit(asyncio.run, coro).result()

        if action == "disconnect":
            result["instruction"] = (
                "Say what was removed and what was NOT: meetings this workspace created "
                "stay in their Google Calendar because other people already hold them.")
            return (result, {"type": "calendar_disconnected", "agent": "alex"})
        return (result, {"type": "calendar_synced",
                         "pulled": result.get("pulled"), "pushed": result.get("pushed")})
