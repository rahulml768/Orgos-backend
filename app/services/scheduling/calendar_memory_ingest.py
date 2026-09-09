"""
Meetings, read into memory the same way mail is.

THE GRAPH HAD ONE REAL INPUT. Measured: 81 edges from email, 29 from talking to Alex, and
nothing else. So a founder could spend an hour with a client, agree three things, and Alex
would know none of it - her card would still hold only what that person had typed. An
assistant that reads your inbox and not your calendar knows a third of your work and speaks
with the confidence of knowing all of it.

WHY THIS FITS THE IDENTITY MODEL EXACTLY. A calendar attendee IS an email address - not a
display name a tool decorated, not a routing token minted per message, the address itself.
That is the one key `resolve_person` treats as certain, so a meeting with
rachel@bettercup.com.au lands on the same card her emails built, with no guessing at all.
Where mail forced a whole apparatus of threads and display names, this needs none of it.

WHAT IS RECORDED AND WHAT IS NOT. That a meeting happened, when, how long, what it was
called, and who was in it - all facts the calendar states. NOT what was decided in it:
nobody transcribed the room, and inventing an outcome from a title is exactly the kind of
confident fiction the rest of this pipeline exists to prevent. What was decided is a
question worth ASKING, which is what the meeting-follow-up pass is for.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger

log = get_logger(__name__)

#: How far back a first pass reaches. Far enough to build a picture from a quiet fortnight,
#: short enough that turning this on does not spend an afternoon re-reading a year.
DEFAULT_LOOKBACK_DAYS = 30

#: Beyond this an "event" is a conference week or someone's leave, not a meeting - and its
#: attendee list is a mailing list rather than a room.
MAX_ATTENDEES = 12


class CalendarMemoryIngest:

    def __init__(self):
        from app.db.client import supabase
        from app.repositories.calendar_repository import CalendarRepository
        from app.repositories.graph_repository import GraphRepository
        from app.repositories.temporal_repository import TemporalRepository
        self._db = supabase
        self._items = CalendarRepository()
        self._graph = GraphRepository()
        self._temporal = TemporalRepository()

    def sweep(self, *, days: int = DEFAULT_LOOKBACK_DAYS, limit: int = 20) -> dict:
        """Read newly-finished meetings for every workspace with a calendar connected.

        Cheap enough to run on the heartbeat: no model call anywhere in this path. What it
        writes are facts the calendar already stated - who, when, how long - so there is
        nothing here to judge and nothing to spend a token on.
        """
        totals = {"meetings": 0, "people": 0}
        try:
            rows = (self._db.table("integrations").select("company_id")
                    .eq("provider", "google_calendar").eq("status", "connected")
                    .execute().data or [])
        except Exception as e:
            log.warning(f"calendar memory sweep: could not list workspaces: {e}")
            return totals
        for cid in {str(r.get("company_id")) for r in rows if r.get("company_id")}:
            try:
                out = self.run(cid, days=days, limit=limit)
                for k in totals:
                    totals[k] += out.get(k, 0)
            except Exception as e:
                log.warning(f"calendar memory sweep failed for {cid}: {e}")
        return totals

    def run(self, company_id: str, *, days: int = DEFAULT_LOOKBACK_DAYS,
            limit: int = 60) -> dict:
        """Read past meetings into memory. Only ones that have already happened.

        A meeting in the future is a plan, and recording "met Rachel" before the meeting
        would put a fact on her card that has not occurred - which the founder would then
        read back as history. The horizon scan already surfaces what is coming; this is
        only what is done.
        """
        now = datetime.now(timezone.utc)
        rows = self._past_meetings(company_id, now - timedelta(days=days), now, limit)
        if not rows:
            return {"meetings": 0, "people": 0}

        ours = self._our_addresses(company_id)
        meetings = people = 0

        for row in rows:
            meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
            attendees = self._attendees(meta, ours)
            if not attendees:
                # Nobody but us: focus time, a reminder, a personal block. Marked read so
                # it is not reconsidered every pass.
                self._mark(row, 0)
                continue

            when = _parse(row.get("scheduled_at"))
            title = str(row.get("title") or "a meeting").strip()[:160]
            length = self._length(row, meta, when)

            for addr in attendees:
                card = self._graph.resolve_person(company_id, addr)
                if not card:
                    continue
                people += 1
                # AND ON THE RELATIONSHIP ITSELF, not only in the timeline below.
                #
                # The observation says what happened once; this says how well we know them,
                # which is the question a warm path turns on. A meeting is the strongest of
                # the three channels because somebody had to accept an invitation - an
                # email we sent proves only that we had an address.
                self._graph.note_contact(
                    card, "meeting", when.isoformat() if when else None)
                # ON THEIR CARD, in their own timeline. Written as a dated event rather than
                # a standing fact, because "met on the 12th" stays true and "in a meeting"
                # stops being true within the hour.
                self._temporal.record(
                    company_id, card.get("name") or addr,
                    f"Met about \"{title}\"{length}",
                    kind="event",
                    observed_at=when.isoformat() if when else None,
                    source="calendar")

            meetings += 1
            self._mark(row, len(attendees))

        log.info(f"calendar memory: {meetings} meeting(s) read, {people} attendance record(s)")
        return {"meetings": meetings, "people": people}

    # ── What to read ──────────────────────────────────────────────────────────

    def _past_meetings(self, company_id: str, start: datetime, end: datetime,
                       limit: int) -> list[dict]:
        try:
            rows = self._items.list_range(company_id, start.isoformat(), end.isoformat(),
                                          content_type="event") or []
        except Exception as e:
            log.warning(f"calendar memory: could not list events: {e}")
            return []

        out = []
        for r in rows:
            if (r.get("status") or "") == "cancelled":
                continue
            meta = r.get("metadata") if isinstance(r.get("metadata"), dict) else {}
            # An all-day entry marks a period, not a meeting - "met about Diwali" is not a
            # thing that happened between two people.
            if meta.get("all_day") or meta.get("memory_ingested_at"):
                continue
            if not _parse(r.get("scheduled_at")):
                continue
            out.append(r)
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def _attendees(meta: dict, ours: set[str]) -> list[str]:
        """Everyone in the room who is not us.

        Our own addresses are removed for the same reason they are removed from a briefing's
        "with ..." line: a card for the founder, built from the founder's own meetings, is a
        record of them meeting themselves.
        """
        seen: list[str] = []
        for a in (meta.get("attendees") or []):
            addr = str(a or "").strip().lower()
            if addr and "@" in addr and addr not in ours and addr not in seen:
                seen.append(addr)
        return seen[:MAX_ATTENDEES]

    @staticmethod
    def _our_addresses(company_id: str) -> set[str]:
        """The same list the reply path and the briefing already use - asked once, here too,
        so "who are we" cannot drift between the three."""
        try:
            from app.services.inbox.reply_identity_service import ReplyIdentityService
            return {a.lower() for a in ReplyIdentityService().known_addresses(company_id) if a}
        except Exception as e:
            log.debug(f"calendar memory: own-address lookup skipped: {e}")
            return set()

    @staticmethod
    def _length(row: dict, meta: dict, start: datetime | None) -> str:
        """" (1h)" when the calendar actually says so, and "" when it does not.

        Never assumed. A default length written onto a card becomes "you spent an hour with
        them" about a fifteen-minute call, and nobody reading it later can tell which part
        was measured.
        """
        ends = _parse(meta.get("ends_at"))
        if not (start and ends and ends > start):
            return ""
        mins = int((ends - start).total_seconds() // 60)
        if mins >= 60:
            hours = mins / 60
            return f" ({hours:.0f}h)" if hours.is_integer() else f" ({hours:.1f}h)"
        return f" ({mins}m)" if mins else ""

    def _mark(self, row: dict, attendee_count: int) -> None:
        """Record that this event has been read, inside the metadata we already own.

        In the jsonb rather than a new column: the marker is ours, it travels with the row,
        and it needs no migration on a table three other services also write to.
        """
        meta = dict(row.get("metadata") or {})
        meta["memory_ingested_at"] = datetime.now(timezone.utc).isoformat()
        meta["memory_attendees"] = attendee_count
        try:
            self._db.table("marketing_calendar_items").update(
                {"metadata": meta}).eq("id", row["id"]).execute()
        except Exception as e:
            log.debug(f"calendar memory: could not mark {row.get('id')}: {e}")


def _parse(value) -> datetime | None:
    """A timestamp from whatever the row carries, or None. Naive values are read as UTC -
    the same assumption the meeting-prep path makes, and disagreeing with it would put the
    same meeting at two different times in two places."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None
