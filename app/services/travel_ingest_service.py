"""Putting the flight in the diary, from the email that confirmed it.

A booking confirmation is the one email that already contains everything a calendar entry
needs and never becomes one. So the diary says Tuesday is free while a boarding pass says
otherwise - and everything that reads that diary, including everything scheduling now
offers to strangers, is wrong about Tuesday in the same way.

NOTHING GOES OUT OF HERE. No message, no invitation, nobody outside the company is touched.
It writes one row. That is why it needs no permission and no approval card: the worst
outcome is a wrong entry the founder deletes in a second, and the best is that Alex stops
offering a client a coffee while they are somewhere over the Arabian Sea.

THE DATE MUST BE QUOTED, NOT RESOLVED. This is the same rule the scheduling reply learned
the hard way - a model asked to produce a date produces one, plausible and sometimes two
years out. Here there is a better bound available, because the answer is IN the email: the
model must hand back the exact run of text it read the time from, and that text has to
appear in the message. It is extraction, which is checkable, rather than inference, which
is not. Anything that fails the check is dropped rather than guessed at.

AND IT DOES NOT DECIDE WHAT MATTERS. A flight, a hotel, a table, an appointment - if it
states a time and a booking, it goes in. Whether the founder cares is a judgement, and the
cost of being wrong about it is one row in a diary they can delete.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.db.client import supabase

log = get_logger(__name__)

#: Messages per model call, and messages per sweep. Same shape as the inbox judge for the
#: same reason: they are cheap read together and each one alone is a round trip.
BATCH = 6
SWEEP_LIMIT = 24

#: A booking further out than this is real and not worth acting on unattended - and a
#: "confirmation" for a date years away is almost always a model misreading a footer.
HORIZON_DAYS = 400

#: Bookings written per sweep, per company.
MAX_PER_SWEEP = 5

MARKER = "travel_checked"
MARKER_LOOKBACK = 600

_SYSTEM = (
    "Each message below either CONFIRMS A BOOKING with a date and time, or does not. "
    "Decide which, and pull out only what the message itself states.\n\n"

    "A booking is something the reader is expected to turn up to or be somewhere for: a "
    "flight, a train, a hotel stay, a restaurant table, an appointment, a ticketed event. "
    "It has already been made - a confirmation, not an offer, not a price alert, not a "
    "reminder to book something, not an advert for one.\n\n"

    "DO NOT WORK OUT A DATE. Copy the one the message states. `quoted` must be the exact "
    "run of characters you read the date and time from, character for character as it "
    "appears - it is checked against the message, and anything that does not match is "
    "thrown away. If the message gives no specific date and time, it is not a booking "
    "here, whatever else it is.\n\n"

    "TIME ZONES: use the one the message states. If it states none, leave `tz` null - a "
    "guessed zone puts a flight in the diary hours from where it belongs.\n\n"

    'Return ONLY JSON: {"items": [{"id": str, "is_booking": bool, "kind": str, '
    '"title": str, "starts_at": str|null, "ends_at": str|null, "tz": str|null, '
    '"location": str|null, "reference": str|null, "quoted": str|null}]}\n'
    "`kind` is one of flight, train, hotel, restaurant, appointment, event, other. "
    "`starts_at`/`ends_at` are ISO 8601. `title` is short and readable - 'Flight BA138 "
    "DEL-LHR', 'Hotel: The Taj', 'Table at Rooh'."
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _normalise(text: str) -> str:
    """Whitespace-insensitive, for comparing a quote against a body.

    Mail bodies arrive with hard wraps, non-breaking spaces and stray tabs that no model
    reproduces exactly. Comparing raw text would fail almost every honest quote, which
    would make the check useless by making it too strict.
    """
    return " ".join(str(text or "").replace(" ", " ").split()).lower()


class TravelIngest:

    def __init__(self):
        from app.repositories.memory_repository import MemoryRepository

        self._memory = MemoryRepository()

    # ── The sweep ────────────────────────────────────────────────────────────

    def run_for_all_companies(self) -> dict:
        totals = {"booked": 0, "checked": 0, "rejected": 0}
        try:
            rows = (supabase.table("inbound_emails").select("*")
                    .in_("attention", ["hold", "surface"])
                    .order("received_at", desc=True)
                    .limit(SWEEP_LIMIT * 4).execute().data) or []
        except Exception as e:
            log.warning(f"travel: could not list mail: {e}")
            return totals

        by_company: dict = {}
        for row in rows:
            by_company.setdefault(row.get("company_id"), []).append(row)
        for company_id, group in by_company.items():
            if not company_id:
                continue
            try:
                for k, v in self.sweep(company_id, group).items():
                    totals[k] = totals.get(k, 0) + v
            except Exception as e:
                log.warning(f"travel failed for {company_id}: {e}")
        return totals

    def sweep(self, company_id: str, rows: list) -> dict:
        counts = {"booked": 0, "checked": 0, "rejected": 0}
        done = self._marked(company_id)
        if done is None:
            # Cannot tell what was already read. Re-reading means a second copy of every
            # flight in the diary.
            return counts

        ours = self._our_conversations(company_id)
        fresh = [r for r in rows
                 if str(r.get("id")) not in done and not self._is_ours(r, ours)
                 ][:SWEEP_LIMIT]
        if not fresh:
            return counts

        for i in range(0, len(fresh), BATCH):
            if counts["booked"] >= MAX_PER_SWEEP:
                break
            batch = fresh[i:i + BATCH]
            found = self._read(batch)
            if found is None:
                # The model could not be asked. Left unmarked so the next tick retries -
                # an email nobody could read is not an email with no booking in it.
                continue
            for row in batch:
                self._mark(company_id, str(row.get("id")))
                counts["checked"] += 1
                item = found.get(str(row.get("id")))
                if not item or not item.get("is_booking"):
                    continue
                if not self._verify(row, item):
                    counts["rejected"] += 1
                    continue
                if self._write(company_id, row, item):
                    counts["booked"] += 1

        if counts["booked"] or counts["rejected"]:
            log.info(f"travel[{company_id[:8]}]: {counts}")
        return counts

    # ── Not our own conversations ────────────────────────────────────────────

    def _our_conversations(self, company_id: str) -> tuple[set, set]:
        """The contacts and threads Alex is mid-negotiation with.

        MEASURED, on the first live run. Ritu replied "Ok around 3 :30." to an offer Alex
        had sent an hour earlier, and this read it as a confirmed appointment and wrote
        "Coffee with Rahul" into the diary. The quote check passed and could not have
        failed: "3 :30" really is in the message. That check asks whether the model
        INVENTED the time, which is a different question from whether anybody confirmed
        anything.

        And the failure compounds rather than sitting still: a phantom entry blocks that
        hour, the busy check reads it, and the next times Alex offers a stranger are
        wrong - our own conversation feeding back in as a fact about the world.

        The bound is structural and needs no model: a booking confirmation comes from a
        business you booked with, never from the person you are still agreeing a time
        with. Anyone with an open or recent scheduling row is that second kind.
        """
        contacts, threads = set(), set()
        try:
            rows = (supabase.table("scheduling_requests")
                    .select("contact_email,thread_id")
                    .eq("company_id", company_id).limit(200).execute().data) or []
        except Exception as e:
            # Unreadable means we cannot tell ours from theirs. Nothing is ingested rather
            # than risking the feedback loop above.
            log.warning(f"travel: could not read scheduling rows: {e}")
            return {"__unreadable__"}, set()
        for r in rows:
            if r.get("contact_email"):
                contacts.add(str(r["contact_email"]).strip().lower())
            if r.get("thread_id"):
                threads.add(str(r["thread_id"]).strip())
        return contacts, threads

    @staticmethod
    def _is_ours(row: dict, ours: tuple[set, set]) -> bool:
        contacts, threads = ours
        if "__unreadable__" in contacts:
            return True
        sender = str(row.get("original_from") or "").strip().lower()
        if sender and sender in contacts:
            return True
        thread = str(row.get("thread_id") or "").strip()
        return bool(thread and thread in threads)

    # ── Reading ──────────────────────────────────────────────────────────────

    def _read(self, batch: list) -> dict | None:
        from app.agents.ceo.agent import _use_primary_provider, _llm_call
        from app.services.content.content_critic import _loads

        parts = []
        for row in batch:
            body = (row.get("raw") or {}).get("TextBody") or row.get("preview") or ""
            parts.append(f"---\nid: {row.get('id')}\n"
                         f"from: {row.get('original_from') or ''}\n"
                         f"subject: {row.get('subject') or ''}\n{str(body)[:2000]}")
        try:
            resp = _llm_call(
                _use_primary_provider(), grok_fast=True,
                messages=[{"role": "system", "content": _SYSTEM},
                          {"role": "user", "content": "\n".join(parts)}],
                temperature=0, max_tokens=1200, reasoning_effort="low",
            )
            parsed = _loads((resp.choices[0].message.content or "").strip())
        except Exception as e:
            log.warning(f"travel: model call failed: {e}")
            return None
        if not isinstance(parsed, dict):
            return None
        return {str(i["id"]): i for i in (parsed.get("items") or [])
                if isinstance(i, dict) and i.get("id")}

    def _verify(self, row: dict, item: dict) -> bool:
        """Did the model read this time, or produce it?

        The check that makes this safe, and it is only possible because the answer is IN
        the email: the quoted text must actually appear in the message. A date the model
        composed will not be there, and a date it composed is how a flight lands in the
        diary on a day nobody is flying.
        """
        starts = _parse(item.get("starts_at"))
        if not starts:
            return False
        if starts < _now() - timedelta(days=1):
            # A confirmation for something that has already happened. Real, and not worth
            # a diary entry - and often a receipt the model read as an upcoming booking.
            return False
        if starts > _now() + timedelta(days=HORIZON_DAYS):
            return False

        quoted = _normalise(item.get("quoted"))
        if len(quoted) < 4:
            return False
        body = (row.get("raw") or {}).get("TextBody") or row.get("preview") or ""
        haystack = _normalise(f"{row.get('subject') or ''} {body}")
        if quoted not in haystack:
            log.info(f"travel: dropping {item.get('title')!r} - the time it claims to "
                     f"have read is not in the message")
            return False
        return True

    # ── Writing ──────────────────────────────────────────────────────────────

    def _write(self, company_id: str, row: dict, item: dict) -> bool:
        """One diary entry. No attendees, so Google notifies nobody."""
        starts = _parse(item.get("starts_at"))
        ends = _parse(item.get("ends_at"))
        kind = str(item.get("kind") or "other").strip().lower()
        # A hotel stay is not a meeting-shaped block: treating a three-night booking as a
        # busy period would make the whole trip unschedulable, which is right for the
        # flights and wrong for the days in between.
        default_minutes = 120 if kind in ("flight", "train") else 60
        if not ends or ends <= starts:
            ends = starts + timedelta(minutes=default_minutes)

        try:
            from app.services.scheduling.calendar_service import CalendarService

            created = CalendarService().create_item(company_id, {
                "title": str(item.get("title") or "Booking")[:200],
                "content_type": "event",
                "status": "scheduled",
                "scheduled_at": starts.isoformat(),
                "body": (f"From: {row.get('original_from') or ''}\n"
                         f"{item.get('location') or ''}\n"
                         f"{('Ref: ' + str(item['reference'])) if item.get('reference') else ''}"
                         ).strip() or None,
                "metadata": {
                    "kind": "travel", "travel_kind": kind,
                    "location": item.get("location"),
                    "reference": item.get("reference"),
                    "ends_at": ends.isoformat(),
                    "duration_minutes": int((ends - starts).total_seconds() // 60),
                    # Traceable back to the email it came from, so a wrong entry can be
                    # explained rather than just deleted.
                    "source_email_id": str(row.get("id")),
                    # No attendees, deliberately: nothing here should ever invite anybody.
                    "attendees": [],
                },
            })
        except Exception as e:
            log.warning(f"travel: could not write {item.get('title')!r}: {e}")
            return False
        if created:
            log.info(f"travel[{company_id[:8]}]: {item.get('title')!r} -> "
                     f"{starts:%a %d %b %H:%M} UTC")
        return bool(created)

    # ── Once per email ───────────────────────────────────────────────────────

    def _marked(self, company_id: str) -> set | None:
        try:
            rows = self._memory.get_by_type(company_id, MARKER, limit=MARKER_LOOKBACK)
            return {(r.get("content") or "").strip() for r in rows}
        except Exception as e:
            log.warning(f"travel: marker read failed, staying quiet: {e}")
            return None

    def _mark(self, company_id: str, key: str) -> None:
        try:
            self._memory.save(company_id, MARKER, title=None, content=key,
                              source="travel_ingest")
        except Exception as e:
            log.debug(f"travel: marker write skipped: {e}")
