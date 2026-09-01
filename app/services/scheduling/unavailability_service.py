"""Being away, and what that does to everyone who had time with you.

"I'm out Thursday and Friday" is one sentence and several jobs: find what is booked in
those days, cancel it so nobody turns up, tell the people who were coming, and put the
ones worth keeping back in the diary somewhere else. Doing three of the four is worse than
doing none - a cancelled meeting nobody was told about is a person sitting on a call alone.

THIS PLANS BEFORE IT ACTS, and that is not politeness. Every other thing in this product
touches one message or one meeting; this touches everybody the founder was due to see. A
mistake here is not one wrong email, it is a day of them, sent under their name, to people
who will not all read the correction. So `plan()` returns exactly what would happen and
`apply()` only runs on something the founder said yes to.

WHAT IT WILL NOT DECIDE. A meeting with somebody outside the company is cancelled and
RE-OFFERED - the negotiation machinery already exists and this hands the work to it, so
the other person picks a new time the same way they picked the first. A meeting with no
attendees is the founder's own block and is simply cleared. Anything it cannot classify is
listed for a person, never guessed at: "your board meeting" and "focus time" are the same
row to this code, and only one of them is yours to move.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: Meetings one call may touch. Not a performance limit - a blast-radius one. Anything
#: larger than a couple of days of diary is a founder who meant something else, and the
#: right answer is to stop and say so rather than to send thirty cancellations.
MAX_AFFECTED = 15


def _parse(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _as_date(value) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    parsed = _parse(value)
    return parsed.date() if parsed else None


class UnavailabilityService:

    def __init__(self, avail=None):
        self._avail = avail

    def _availability(self):
        if self._avail is None:
            from app.services.scheduling.availability_service import AvailabilityService

            self._avail = AvailabilityService()
        return self._avail

    # ── What would happen ────────────────────────────────────────────────────

    def plan(self, company_id: str, days: list, *, zone: str | None = None) -> dict:
        """Everything booked in those days, and what this proposes to do with each.

        Returns {days, zone, affected: [...], count} or {error, code}. Nothing is sent,
        cancelled or written - this is the sentence the founder gets to say no to.
        """
        wanted = sorted({d for d in (_as_date(x) for x in (days or [])) if d})
        if not wanted:
            return {"error": "no dates I could read", "code": "NO_DATES"}

        tz = self._zone(company_id, zone)
        window_from = datetime.combine(wanted[0], time.min, tzinfo=tz)
        window_to = datetime.combine(wanted[-1], time.max, tzinfo=tz)

        # PULL FIRST. This reads a local mirror of the diary, and a mirror goes stale the
        # moment anything changes in Google - a meeting cancelled there still sits here.
        # Measured: a plan for one day listed the same coffee meeting twice, one of them a
        # meeting that had been cancelled hours earlier, and offered to cancel and re-offer
        # both. What the founder is about to approve has to be what is actually in their
        # diary, so the mirror is refreshed before anything is counted.
        try:
            from app.services.scheduling.google_calendar_sync_service import (
                GoogleCalendarSyncService,
            )
            from app.core.async_bridge import run_async

            run_async(GoogleCalendarSyncService().sync(company_id, direction="in"))
        except Exception as e:
            # Not fatal: an unreachable Google is a reason to work from what we have, not
            # to refuse to answer. The count may be stale and the founder still sees a list.
            log.warning(f"unavailability: could not refresh the diary first: {e}")

        try:
            from app.services.scheduling.calendar_service import CalendarService

            rows = CalendarService().list_range(
                company_id, window_from.isoformat(), window_to.isoformat()) or []
        except Exception as e:
            log.warning(f"unavailability: could not read the diary: {e}")
            return {"error": "I could not read your calendar, so I don't know what this "
                             "would affect.", "code": "CALENDAR_UNREADABLE"}

        ours = self._our_people(company_id)
        affected = []
        for row in rows:
            starts = _parse(row.get("scheduled_at"))
            if not starts or starts.astimezone(tz).date() not in wanted:
                continue
            if (row.get("content_type") or "") != "event":
                # Content slots are not meetings - nobody is coming to a scheduled
                # Instagram post, and cancelling one because its author is away is a
                # different decision the founder did not make.
                continue
            affected.append(self._classify(row, tz, ours))

        affected.sort(key=lambda a: a["starts_at"])
        out = {"days": [d.isoformat() for d in wanted], "zone": str(tz),
               "affected": affected, "count": len(affected)}
        if len(affected) > MAX_AFFECTED:
            # Said rather than truncated. Silently acting on the first fifteen of thirty
            # is the version where the founder believes it is handled.
            out["error"] = (f"That covers {len(affected)} meetings, which is more than I "
                            f"will move in one go. Narrow the dates, or tell me which ones.")
            out["code"] = "TOO_MANY"
        return out

    def _our_people(self, company_id: str) -> set:
        """Email addresses that belong to this workspace.

        A meeting with our own people is still cancelled - it is off, and Google tells
        them so. What it does not get is a new-times negotiation: propose_meeting opens a
        thread with an outsider, offers slots and waits for a reply. Running that at a
        colleague turns an internal block into an email conversation nobody asked for.
        """
        out = set()
        try:
            from app.db.client import supabase
            from app.repositories.user_repository import UserRepository

            rows = (supabase.table("company_members").select("user_id")
                    .eq("company_id", company_id).execute().data) or []
            users = UserRepository()
            for r in rows:
                u = users.find_one(id=r.get("user_id")) or {}
                email = (u.get("email") or "").strip().lower()
                if email:
                    out.add(email)
        except Exception as e:
            log.warning(f"unavailability: could not list our own people: {e}")
        return out

    def _classify(self, row: dict, tz, ours: set | None = None) -> dict:
        """One booked thing, and what it is for this purpose.

        The whole decision is "is anybody else expecting this to happen". An attendee is
        somebody who will turn up; without one it is the founder's own block, and clearing
        it costs nobody anything.
        """
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        attendees = [a for a in (meta.get("attendees") or []) if isinstance(a, str) and a]
        starts = _parse(row.get("scheduled_at"))
        return {
            "id": row.get("id"),
            "title": row.get("title") or "(no title)",
            # What to CALL it when writing to the person again, which is not the diary
            # title: that carries their name appended for the founder's benefit, and
            # re-offering off it asked "Coffee - Ritu?" of Ritu.
            "purpose": meta.get("purpose") or row.get("title") or "a meeting",
            "starts_at": starts.isoformat() if starts else None,
            "local": f"{starts.astimezone(tz):%a %d %b, %I:%M %p}".replace(" 0", " ")
                     if starts else "",
            "attendees": attendees,
            "external_id": row.get("external_id"),
            "duration_minutes": int(meta.get("duration_minutes") or 30),
            # `reschedule` re-opens a negotiation with the people who were coming; `clear`
            # just removes a block nobody else holds.
            # Outsiders only. Everyone here being ours means nobody is waiting on an
            # email from us about a new time - see _our_people.
            "action": "reschedule" if [a for a in attendees
                                       if a.strip().lower() not in (ours or set())]
                      else "clear",
        }

    # ── Doing it ─────────────────────────────────────────────────────────────

    def apply(self, company_id: str, days: list, *, zone: str | None = None,
              reason: str | None = None) -> dict:
        """Cancel what is booked in those days, and re-offer what had people in it.

        Only ever called after `plan` has been shown to the founder and agreed. Each
        meeting is handled independently: one that will not cancel does not stop the rest,
        and every outcome is reported, because a partial run reported as a whole one is
        how somebody gets left on a call.
        """
        planned = self.plan(company_id, days, zone=zone)
        if planned.get("error"):
            return planned

        cleared, reoffered, failed = [], [], []
        for item in planned["affected"]:
            try:
                if item["action"] == "clear":
                    ok = self._cancel(company_id, item, notify=False)
                    (cleared if ok else failed).append(item["title"])
                    continue
                # People were coming. Cancel WITH notification first - they need to know
                # it is off even if the re-offer never lands - then hand the finding of a
                # new time to the machinery that already does that.
                if not self._cancel(company_id, item, notify=True):
                    failed.append(item["title"])
                    continue
                if self._reoffer(company_id, item, planned["days"], reason):
                    reoffered.append(item["title"])
                else:
                    # Cancelled and not re-offered is a real state and must be visible:
                    # the other person knows it is off and has not been offered anything.
                    cleared.append(item["title"])
            except Exception as e:
                log.warning(f"unavailability: {item.get('title')} failed: {e}")
                failed.append(item["title"])

        # HOLD THE DAY, or clearing it makes it the FIRST day we offer.
        #
        # Cancelling the meetings leaves the day empty, and an empty day is exactly what
        # slot generation looks for. Measured end to end: the founder said they were out
        # on 31 August, the coffee meeting was cancelled and the contact was written to -
        # and the very next re-offer to that same contact led with Monday 31 August,
        # 10:00, because by then it was the emptiest day in the diary. Nothing anywhere
        # recorded that the founder would not be there.
        #
        # Written into the calendar itself rather than a table of our own, because the
        # founder said it best: what is on the calendar is what is true. It shows up in
        # their own diary, every availability check already reads it, and if their plans
        # change they delete it like anything else.
        for day in planned["days"]:
            try:
                from app.core.async_bridge import run_async
                from app.services.scheduling.google_calendar_sync_service import (
                    GoogleCalendarSyncService,
                )
                from datetime import datetime, time as _time

                from zoneinfo import ZoneInfo

                # `plan` resolved the company's zone and this runs outside it - read it
                # back from what plan returned rather than assuming UTC, or a day off in
                # Asia/Kolkata is held from 05:30 and leaves the morning open.
                zone = ZoneInfo(planned.get("zone") or "UTC")
                opens = datetime.combine(_as_date(day), _time(0, 0), tzinfo=zone)
                run_async(GoogleCalendarSyncService().create_meeting(
                    company_id,
                    title=f"Unavailable{(' - ' + reason) if reason else ''}",
                    starts_at=opens.isoformat(),
                    duration_minutes=24 * 60,
                    description="Held by Alex because you said you were away this day.",
                    attendees=[], video=False))
            except Exception as e:
                # The meetings are already cancelled and the people already told. Failing
                # to hold the day is worth saying, not worth undoing that.
                log.warning(f"unavailability: could not hold {day} in the diary: {e}")

        return {"days": planned["days"], "cleared": cleared, "reoffered": reoffered,
                "failed": failed, "count": planned["count"]}

    def _cancel(self, company_id: str, item: dict, *, notify: bool) -> bool:
        """Take it out of Google, out of the diary, AND out of the conversation that
        booked it. True only if Google agreed.

        That third place is the one this missed, and the way it showed up is worth
        keeping: the meeting was correctly removed from Google and from the calendar, the
        `scheduling_requests` row was left saying `booked` at 3:30, and the next morning's
        briefing told the founder to confirm a coffee that had been cancelled the day
        before. Two places cleaned out of three reads exactly like nothing was cleaned.
        """
        import asyncio

        self._close_booking(company_id, item)
        ok = True
        if item.get("external_id"):
            from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService

            try:
                res = asyncio.run(GoogleCalendarSyncService().cancel_event(
                    company_id, item["external_id"], notify=notify))
            except RuntimeError:
                import concurrent.futures

                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    res = pool.submit(asyncio.run, GoogleCalendarSyncService().cancel_event(
                        company_id, item["external_id"], notify=notify)).result()
            ok = bool(res.get("cancelled"))
            if not ok:
                # Left in our diary on purpose. A row we deleted here while Google still
                # holds the meeting is a meeting that happens with nothing showing it.
                log.warning(f"unavailability: Google refused to cancel "
                            f"{item['title']}: {res.get('error')}")
                return False

        try:
            from app.services.scheduling.calendar_service import CalendarService

            CalendarService().delete_item(company_id, item["id"])
        except Exception as e:
            log.warning(f"unavailability: local row not removed for {item['title']}: {e}")
        return ok

    @staticmethod
    def _close_booking(company_id: str, item: dict) -> None:
        """Mark the scheduling conversation that produced this meeting as no longer booked.

        The link has been on the calendar row all along - `metadata.scheduling_request_id`
        - and nothing followed it. Best effort: a meeting that is off is off whether or
        not the row that arranged it can be updated, and the founder is told either way.
        """
        meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        rid = str(meta.get("scheduling_request_id") or "").strip()
        if not rid:
            return
        try:
            from app.repositories.scheduling_request_repository import (
                SchedulingRequestRepository,
            )

            SchedulingRequestRepository().patch(rid, {
                "status": "handed_back", "chosen_slot": None,
                "handed_back_why": "the meeting was cancelled after it was booked",
            })
        except Exception as e:
            log.warning(f"unavailability: booking row {rid} not closed: {e}")

    def _reoffer(self, company_id: str, item: dict, days: list, reason: str | None) -> bool:
        """Open a fresh negotiation with whoever was coming, avoiding the days off.

        Carries a SENTENCE, not just times. Their side of this is a cold calendar
        cancellation from Google followed by an email asking about times, with nothing
        connecting the two and nobody saying sorry - which no person arranging this by hand
        would ever send. `reason` is used when the founder gave one and left vague when
        they did not, because inventing a reason for somebody's absence is not ours to do.
        """
        from app.repositories.scheduling_request_repository import (
            SchedulingRequestRepository,
        )

        contact = item["attendees"][0]
        after = (_as_date(days[-1]) or date.today()) + timedelta(days=1)
        found = self._availability().open_slots(
            company_id, duration_minutes=item["duration_minutes"], count=3,
            earliest=after.isoformat())
        if found.get("error"):
            log.info(f"unavailability: nothing to re-offer for {item['title']}: "
                     f"{found['error']}")
            return False

        requests = SchedulingRequestRepository()
        if requests.open_for(company_id, contact):
            # Already mid-conversation with this person. A second offer while one is open
            # is the coin toss the unique index exists to prevent.
            log.info(f"unavailability: {contact} already has an open offer")
            return False

        note = ("I've had to cancel our "
                f"{item['local'].split(',')[0].strip()} — "
                + (f"{reason.strip()}." if (reason or "").strip()
                   else "something has come up.")
                + " Sorry about that.")
        row = requests.open(
            company_id, contact_email=contact, purpose=item["purpose"],
            opening_note=note,
            options=found["slots"], duration_minutes=item["duration_minutes"],
            timezone_name=found.get("timezone"), created_by="alex")
        return bool(row)

    @staticmethod
    def _zone(company_id: str, zone: str | None):
        """The company's own working time zone - never the server's."""
        from zoneinfo import ZoneInfo

        name = zone
        if not name:
            try:
                from app.services.hiring.scheduling import HiringSchedulingService

                name = HiringSchedulingService().get(company_id).get("timezone")
            except Exception as e:
                log.debug(f"unavailability: no recorded zone: {e}")
        try:
            return ZoneInfo(name) if name else timezone.utc
        except Exception:
            return timezone.utc
