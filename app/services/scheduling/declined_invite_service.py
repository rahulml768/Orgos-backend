"""They said no to the time, not to the meeting.

A declined invitation is the clearest signal in the whole calendar and the product could
not see it: `responseStatus` was thrown away on sync, so a meeting somebody had already
turned down sat in the diary looking exactly like one they had accepted. The first anyone
learned was an empty call.

It is also the cheapest thing to act on, because the machinery already exists. "I'm out
Thursday" and "they declined Thursday" end in the same place - a slot that is not happening
and a person who still needs a time - so this is the same loop with a different trigger,
and the trigger is a fact Google states rather than anything a model decided.

BOUNDED TO THE ONE CASE THAT HAS ONE ANSWER: exactly one guest, and they declined. Then
the meeting is over - nobody is coming - and offering them another time is the only
sensible move. With two guests and one decline it is a judgement nobody here can make: the
meeting may go ahead without them, or it may be pointless, and which one depends on who
they were. That goes to the founder untouched.

AND IT ONLY LOOKS FORWARD. A declined invitation for last Tuesday is a fact about the
past. Cancelling it changes nothing and re-offering it is a conversation about a meeting
nobody is still thinking about.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: How far ahead to look. Beyond this a decline is worth knowing about and not worth acting
#: on unattended - plans that far out change for reasons the calendar cannot see.
HORIZON_DAYS = 45

#: Declines acted on per company per sweep.
MAX_PER_SWEEP = 5

#: Where "we already handled this decline" is remembered.
MARKER = "invite_declined_handled"
MARKER_LOOKBACK = 400

DECLINED = "declined"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _parse(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


class DeclinedInviteService:

    def __init__(self, avail=None):
        self._avail = avail
        from app.repositories.memory_repository import MemoryRepository

        self._memory = MemoryRepository()

    def _availability(self):
        if self._avail is None:
            from app.services.scheduling.availability_service import AvailabilityService

            self._avail = AvailabilityService()
        return self._avail

    # ── The sweep ────────────────────────────────────────────────────────────

    def run_for_all_companies(self) -> dict:
        totals = {"reoffered": 0, "handed_back": 0, "skipped": 0}
        try:
            from app.repositories.company_repository import CompanyRepository

            companies = CompanyRepository().get_all()
        except Exception as e:
            log.warning(f"declines: list companies failed: {e}")
            return totals
        for c in companies:
            cid = c.get("id")
            if not cid:
                continue
            try:
                for k, v in self.sweep(cid).items():
                    totals[k] = totals.get(k, 0) + v
            except Exception as e:
                log.warning(f"declines failed for {cid}: {e}")
        return totals

    def sweep(self, company_id: str) -> dict:
        counts = {"reoffered": 0, "handed_back": 0, "skipped": 0}
        done = self._marked(company_id)
        if done is None:
            # Cannot tell what was already handled. Acting again means cancelling a
            # meeting twice and offering the same person times twice.
            return counts

        # A decline happens in Google, while `_declined` reads our local mirror. Without
        # refreshing first, this automatic pass only notices a decline after somebody
        # manually presses Sync. Pull only: observing Google must not push unrelated rows.
        try:
            from app.core.async_bridge import run_async
            from app.services.scheduling.google_calendar_sync_service import (
                GoogleCalendarSyncService,
            )

            synced = run_async(
                GoogleCalendarSyncService().sync(company_id, direction="in")) or {}
            if synced.get("errors"):
                log.warning(f"declines: calendar refresh was partial: {synced['errors']}")
        except Exception as e:
            # Continue from the last known diary: a temporary Google outage should not
            # hide a decline that the mirror already contains.
            log.warning(f"declines: could not refresh the diary first: {e}")

        for row in self._declined(company_id):
            if counts["reoffered"] >= MAX_PER_SWEEP:
                break
            rid = str(row.get("id") or "")
            if not rid or rid in done:
                counts["skipped"] += 1
                continue
            try:
                outcome = self.handle(company_id, row)
            except Exception as e:
                log.warning(f"declines: {row.get('title')} failed: {e}")
                counts["skipped"] += 1
                continue
            self._mark(company_id, rid)
            counts[outcome] = counts.get(outcome, 0) + 1

        if counts["reoffered"] or counts["handed_back"]:
            log.info(f"declines[{company_id[:8]}]: {counts}")
        return counts

    def _declined(self, company_id: str) -> list:
        """Future meetings somebody has turned down."""
        try:
            from app.services.scheduling.calendar_service import CalendarService

            rows = CalendarService().list_range(
                company_id, _iso(_now()),
                _iso(_now() + timedelta(days=HORIZON_DAYS))) or []
        except Exception as e:
            log.warning(f"declines: could not read the diary: {e}")
            return []

        out = []
        for row in rows:
            if (row.get("content_type") or "") != "event":
                continue
            meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
            status = meta.get("attendee_status") or {}
            if not isinstance(status, dict):
                continue
            if any(str(v).lower() == DECLINED for v in status.values()):
                out.append(row)
        return out

    # ── One decline ──────────────────────────────────────────────────────────

    def handle(self, company_id: str, row: dict) -> str:
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        status = {k: str(v).lower() for k, v in (meta.get("attendee_status") or {}).items()}
        declined = [e for e, s in status.items() if s == DECLINED]
        title = row.get("title") or "the meeting"

        if len(status) != 1:
            # More than one guest. Whether it still goes ahead depends on who declined,
            # and that is not a fact the calendar holds.
            self._tell(company_id, row, (
                f"{declined[0]} declined {title}"
                + (f" (and {len(declined) - 1} more)" if len(declined) > 1 else "")
                + f". {len(status) - len(declined)} others are still on it, so I have left "
                  f"it alone - your call whether it still works."))
            return "handed_back"

        contact = declined[0]
        when = _parse(row.get("scheduled_at"))
        duration = int(meta.get("duration_minutes") or 30)

        # Nobody is coming. The meeting is over whatever the diary says, and leaving it
        # there is how an hour stays blocked for a call that will not happen.
        cancelled = self._cancel(company_id, row)

        found = self._availability().open_slots(
            company_id, duration_minutes=duration, count=3,
            earliest=_iso(when + timedelta(minutes=duration)) if when else None,
                                         allow_outside_hours=True)
        if found.get("error"):
            self._tell(company_id, row, (
                f"{contact} declined {title}. I have taken it out of your diary and have "
                f"nothing free to offer instead - over to you."))
            return "handed_back"

        purpose = meta.get("purpose") or title
        if not self._reoffer(company_id, contact, purpose, found, duration, when):
            self._tell(company_id, row, (
                f"{contact} declined {title}. It is out of your diary; I could not open a "
                f"new conversation with them - you may already have one running."))
            return "handed_back"

        self._tell(company_id, row, (
            f"{contact} declined {title}"
            + (f" on {self._local(when, found.get('timezone'))}" if when else "")
            + ". I have cleared it"
            + ("" if cancelled else " here (Google would not take the cancellation)")
            + " and have new times ready to go to them."))
        return "reoffered"

    def _reoffer(self, company_id: str, contact: str, purpose: str, found: dict,
                 duration: int, when: datetime | None) -> bool:
        from app.repositories.scheduling_request_repository import (
            SchedulingRequestRepository,
        )

        requests = SchedulingRequestRepository()
        if requests.open_for(company_id, contact):
            # Already mid-conversation with them. A second offer while one is open is the
            # coin toss the unique index exists to prevent.
            return False
        note = ("I saw that time doesn't work for you - sorry about that. "
                "Here are some others.")
        row = requests.open(
            company_id, contact_email=contact, purpose=purpose,
            options=found["slots"], duration_minutes=duration,
            timezone_name=found.get("timezone"), created_by="alex",
            opening_note=note)
        return bool(row)

    def _cancel(self, company_id: str, row: dict) -> bool:
        """Out of Google, out of the diary, and out of the row that booked it.

        `notify=False` - the one guest already declined, so they know. The third place is
        the same one the days-off path missed: a `scheduling_requests` row left saying
        `booked` is what the next morning's briefing reads.
        """
        import asyncio

        from app.services.scheduling.unavailability_service import UnavailabilityService

        UnavailabilityService._close_booking(company_id, row)
        ok = True
        if row.get("external_id"):
            from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService

            coro = GoogleCalendarSyncService().cancel_event(
                company_id, row["external_id"], notify=False)
            try:
                res = asyncio.run(coro)
            except RuntimeError:
                import concurrent.futures

                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    res = pool.submit(asyncio.run, coro).result()
            ok = bool(res.get("cancelled"))
            if not ok:
                # Left here on purpose: a row deleted while Google still holds the meeting
                # is a meeting that happens with nothing showing it.
                log.warning(f"declines: Google refused to cancel {row.get('title')}: "
                            f"{res.get('error')}")
                return False

        try:
            from app.services.scheduling.calendar_service import CalendarService

            CalendarService().delete_item(company_id, row["id"])
        except Exception as e:
            log.warning(f"declines: local row not removed: {e}")
        return ok

    # ── Telling the founder ──────────────────────────────────────────────────

    def _tell(self, company_id: str, row: dict, line: str) -> None:
        """Their diary and their name on it, so they hear about this either way."""
        try:
            from app.repositories.company_repository import CompanyRepository
            from app.services.social.digest_delivery import deliver
            from app.services.scheduling.meeting_audience import TEAM, classify

            company = CompanyRepository().get_by_id(company_id)
            if not company:
                return
            meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
            from app.services.social.digest_delivery import owner_email

            audience = classify(company, meta.get("attendees") or [],
                                owner_email(company.get("owner_id") or ""))
            deliver(
                company_id, company, line,
                header=":calendar: *Scheduling*\n\n",
                subject=f"Declined: {row.get('title') or 'a meeting'}",
                kind="scheduling", subject_id=str(row.get("id") or "") or None,
                # A decline names an outsider. Same gate as everything else that mentions
                # who somebody was meeting.
                broadcast=audience["audience"] == TEAM,
            )
        except Exception as e:
            log.debug(f"declines: founder not notified: {e}")

    @staticmethod
    def _local(when: datetime | None, zone: str | None) -> str:
        from zoneinfo import ZoneInfo

        if not when:
            return ""
        try:
            tz = ZoneInfo(zone) if zone else timezone.utc
        except Exception:
            tz = timezone.utc
        return f"{when.astimezone(tz):%a %d %b, %I:%M %p}".replace(" 0", " ")

    # ── Once per meeting ─────────────────────────────────────────────────────

    def _marked(self, company_id: str) -> set | None:
        try:
            rows = self._memory.get_by_type(company_id, MARKER, limit=MARKER_LOOKBACK)
            return {(r.get("content") or "").strip() for r in rows}
        except Exception as e:
            log.warning(f"declines: marker read failed, staying quiet: {e}")
            return None

    def _mark(self, company_id: str, key: str) -> None:
        try:
            self._memory.save(company_id, MARKER, title=None, content=key,
                              source="declined_invite")
        except Exception as e:
            log.debug(f"declines: marker write skipped: {e}")
