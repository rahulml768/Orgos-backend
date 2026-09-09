"""Open questions about WHEN, and the times that were offered.

The sibling of `open_questions`: that table is what Alex asked the FOUNDER and is waiting
on; this is what Alex asked somebody OUTSIDE the company. The difference that earns it a
table of its own is `options` - a question about when has a bounded set of right answers,
and storing them is what lets a reply four days later mean something without letting it
mean anything.
"""

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.db.base_repository import BaseRepository

log = get_logger(__name__)

#: How long an offer stays live. Long enough to survive a holiday, short enough that the
#: product is not still believing it is mid-negotiation with somebody who moved on.
DEFAULT_TTL_DAYS = 7

#: Re-offers allowed after a counter-proposal. The third ask is the last one: a fourth is
#: not persistence, it is a bot nobody can turn off, sent under the founder's name.
MAX_ROUNDS = 3

# `handling` is open too: a sweep is mid-decision on it. Leaving it out would make an
# offer look closed for the seconds a sweep holds it, and `propose_meeting` would
# cheerfully send the same person a second set of times.
# `needs_founder` is open too - a time is on the table, waiting on the founder.
# Left out, `open_for` reported no live thread and the same contact could be sent
# a second set of times underneath the one still being decided.
OPEN_STATUSES = ("pending_send", "offered", "handling", "needs_founder")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _is_missing_column(exc: Exception) -> bool:
    """A write that named a column this database does not have yet.

    Written against the error PostgREST actually returns, which was worth checking rather
    than assuming: it is `PGRST204 - Could not find the 'x' column of 'y' in the schema
    cache`, and never the "does not exist" wording that Postgres itself uses. Matching the
    wrong one meant the fallback below never ran, and a workspace one migration behind
    could not open a scheduling conversation at all.
    """
    text = str(exc).lower()
    return "pgrst204" in text or ("could not find" in text and "column" in text)


class SchedulingRequestRepository(BaseRepository):

    def __init__(self):
        super().__init__("scheduling_requests")

    # ── Opening one ──────────────────────────────────────────────────────────

    def open(self, company_id: str, *, contact_email: str, purpose: str,
             options: list, duration_minutes: int = 30, contact_name: str | None = None,
             timezone_name: str | None = None, created_by: str | None = None,
             account_ref: str | None = None, reply_from: str | None = None,
             window_from: str | None = None, window_to: str | None = None,
             opening_note: str | None = None,
             ttl_days: int = DEFAULT_TTL_DAYS) -> dict | None:
        """Record having offered. Returns None when one is already open for this contact.

        None is not an error to report as a failure - it is the unique index doing its job,
        and the caller's right move is to show the offer that already exists rather than to
        send a second set of times to the same person.
        """
        record = {
            "company_id": company_id,
            "contact_email": (contact_email or "").strip().lower()[:320],
            "contact_name": (contact_name or "").strip()[:200] or None,
            "purpose": (purpose or "").strip()[:500],
            "duration_minutes": max(15, int(duration_minutes or 30)),
            "options": [str(o) for o in (options or [])],
            "timezone": timezone_name,
            "status": "pending_send",
            "created_by": created_by,
            "expires_at": _iso(_now() + timedelta(days=ttl_days)),
            # Settled once and carried, so every later message in this conversation comes
            # from the same mailbox and inside the same bounds the founder asked for.
            "reply_account_ref": account_ref,
            "reply_from": reply_from,
            "window_from": window_from,
            "window_to": window_to,
            # Why these times are being offered, when it is not simply the first ask.
            "opening_note": (opening_note or "").strip()[:300] or None,
        }
        try:
            res = self._db.table(self._table).insert(record).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            if _is_missing_column(e):
                # Migration 108 has not run. The conversation is worth more than the two
                # fields it adds, so open it without them rather than refusing to schedule
                # at all - the send then falls back to the primary and says so.
                log.warning("scheduling: migration 108/109 not applied - opening without a "
                            "settled sender, window or note")
                for key in ("reply_account_ref", "reply_from", "window_from",
                            "window_to", "opening_note"):
                    record.pop(key, None)
                try:
                    res = self._db.table(self._table).insert(record).execute()
                    return res.data[0] if res.data else None
                except Exception as e2:
                    e = e2
            if "duplicate" in str(e).lower() or "unique" in str(e).lower():
                log.info(f"scheduling: {contact_email} already has an open offer")
                return None
            log.warning(f"scheduling request could not be opened: {e}")
            return None

    # ── Reading ──────────────────────────────────────────────────────────────

    def open_for(self, company_id: str, contact_email: str) -> dict | None:
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("company_id", company_id)
                    .eq("contact_email", (contact_email or "").strip().lower())
                    .in_("status", list(OPEN_STATUSES))
                    .limit(1).execute().data) or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"scheduling request lookup failed: {e}")
            return None

    def live(self, company_id: str | None = None, limit: int = 50) -> list:
        """Offers that have been sent and not yet settled or expired.

        `needs_founder` is in here as well as `offered`. A thread parked on the founder is
        still a thread the other person can write to, and while it was left out nobody read
        what they wrote: measured, a contact replied "not available, can we do the 8th
        instead" to a request that was waiting on the founder about a DIFFERENT hour, and
        the sweep passed over it in silence. Worse than the silence: the founder was still
        being asked to approve the old time, and a "yes" would have booked something the
        contact had already moved on from.

        Nothing here acts on its own - `_reply_to` only returns messages that arrived after
        the row was last touched, so a parked thread stays parked until they write again.
        """
        try:
            q = (self._db.table(self._table).select("*")
                 .in_("status", ("offered", "needs_founder"))
                 .gt("expires_at", _iso(_now()))
                 .order("expires_at").limit(limit))
            if company_id:
                q = q.eq("company_id", company_id)
            return q.execute().data or []
        except Exception as e:
            log.warning(f"scheduling: could not list live offers: {e}")
            return []

    def claim(self, request_id: str) -> bool:
        """Take this offer to work on, and say whether we got it.

        TWO RUNS CANNOT BOOK THE SAME MEETING. The sweep reads the live offers, then for
        each one reads the reply and acts - and between those two steps another sweep can
        start. Both see `offered`, both read the same acceptance, and both put it in the
        diary: measured, one reply produced TWO identical calendar events and the contact
        received two invitations for the same coffee.

        The claim is the update itself. `status` is filtered in the WHERE clause, so the
        database decides the winner: the first caller changes a row and gets it back, the
        second matches nothing and is told to leave it alone. ``needs_founder`` is
        claimable too: a new contact reply supersedes the held time, and ``handle``
        withdraws that stale founder question before reading the new answer.
        """
        try:
            got = (self._db.table(self._table)
                   .update({"status": "handling"})
                   .eq("id", request_id)
                   .in_("status", ("offered", "needs_founder"))
                   .execute().data) or []
            return bool(got)
        except Exception as e:
            log.warning(f"scheduling: could not claim {request_id}: {e}")
            return False

    def release(self, request_id: str) -> None:
        """Put an unfinished offer back, so the next sweep picks it up again.

        Used when the reply was not readable yet - no answer in the inbox, or the model was
        unavailable. Those are "try again later", not outcomes.
        """
        try:
            (self._db.table(self._table).update({"status": "offered"})
             .eq("id", request_id).eq("status", "handling").execute())
        except Exception as e:
            log.warning(f"scheduling: could not release {request_id}: {e}")

    def pending_send(self, limit: int = 25) -> list:
        """Offers written but not yet in anybody's inbox, across all companies.

        Round one never sits here for long - `propose_meeting` sends it in the same turn.
        These are re-offers after a counter, plus anything whose send is waiting on an
        approval the founder has not opened.
        """
        try:
            return (self._db.table(self._table).select("*")
                    .eq("status", "pending_send")
                    .gt("expires_at", _iso(_now()))
                    .order("created_at").limit(limit).execute().data) or []
        except Exception as e:
            log.warning(f"scheduling: could not list unsent offers: {e}")
            return []

    def overdue(self, limit: int = 50) -> list:
        """Sent, unanswered, and past their expiry - across all companies."""
        try:
            return (self._db.table(self._table).select("*")
                    .in_("status", list(OPEN_STATUSES))
                    .lte("expires_at", _iso(_now()))
                    .order("expires_at").limit(limit).execute().data) or []
        except Exception as e:
            log.warning(f"scheduling: could not list overdue offers: {e}")
            return []

    # ── Moving one along ─────────────────────────────────────────────────────

    def get(self, request_id: str) -> dict | None:
        """One request by id. Callers that act on it must still check the company."""
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("id", request_id).limit(1).execute().data) or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"scheduling request unreadable: {e}")
            return None

    def patch(self, request_id: str, data: dict) -> dict | None:
        payload = {**data, "updated_at": _iso(_now())}
        try:
            res = (self._db.table(self._table).update(payload)
                   .eq("id", request_id).execute())
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"scheduling request {request_id} could not be updated: {e}")
            return None

    def mark_sent(self, request_id: str, *, thread_id: str | None = None,
                  message_id: str | None = None) -> dict | None:
        """The offer is now really in somebody's inbox. Only now is it `offered`."""
        return self.patch(request_id, {k: v for k, v in {
            "status": "offered", "thread_id": thread_id, "message_id": message_id,
        }.items() if v is not None})

    def book(self, request_id: str, *, chosen_slot: str,
             calendar_item_id: str | None = None,
             external_event_id: str | None = None) -> dict | None:
        return self.patch(request_id, {
            "status": "booked", "chosen_slot": chosen_slot,
            "calendar_item_id": calendar_item_id,
            "external_event_id": external_event_id,
        })

    def hand_back(self, request_id: str, why: str) -> dict | None:
        """Give it to a person, and say why in words they can act on.

        Not a failure state. Most of what a scheduling conversation can turn into is
        something no model should settle - a change of scope, a different attendee, a
        question about the meeting rather than its time.
        """
        return self.patch(request_id, {"status": "handed_back",
                                       "handed_back_why": (why or "")[:500]})

    def close(self, request_id: str, status: str) -> dict | None:
        if status not in ("declined", "expired", "booked", "handed_back"):
            raise ValueError(f"not a closing status: {status}")
        return self.patch(request_id, {"status": status})

    def next_round(self, request_id: str, *, options: list, round_no: int) -> dict | None:
        """Re-offer after a counter-proposal we could not take."""
        return self.patch(request_id, {
            "options": [str(o) for o in (options or [])],
            "round": round_no,
            "status": "pending_send",
            "expires_at": _iso(_now() + timedelta(days=DEFAULT_TTL_DAYS)),
        })
