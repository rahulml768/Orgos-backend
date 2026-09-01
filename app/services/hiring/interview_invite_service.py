"""Offering interview times, and letting the candidate pick one.

The pipeline could record an interview and score it, but arranging one happened somewhere
else entirely - in an inbox, over several days, invisible to everything here. A stage would
sit at `screened` for a week and nothing showed why, because the reason was "we are still
trying to find a time" and that is not a state anything could see.

Three things this is careful about.

It offers rather than books. A time the company picked alone is a time somebody has to be
told about and often has to change; the candidate choosing is both less work and the only
version that ends with a slot they can actually make.

It says what it cannot see. Proposed times are checked against what this company has
already scheduled HERE. Anything on somebody's personal calendar is invisible to it, and
pretending otherwise would produce a double-booking with our name on it - so where the
check is partial it says so rather than implying a clean diary.

And an invitation expires. One with no end date gets accepted in March for a role that was
filled in January, and the person who accepted it is owed an answer nobody expects to give.
"""

from __future__ import annotations

import asyncio
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from app.core.logger import get_logger
from app.db.base_repository import BaseRepository
from app.repositories.candidate_repository import CandidateRepository

log = get_logger(__name__)

#: How long an offered set of times stays valid. Long enough for somebody to reply after a
#: weekend, short enough that a filled role does not keep taking bookings.
DEFAULT_TTL_DAYS = 10

#: Slots offered at once. More than a handful is not more helpful - it reads as a form.
MAX_OPTIONS = 8


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _parse(value) -> datetime | None:
    try:
        text = str(value).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


class InterviewInviteRepository(BaseRepository):

    def __init__(self):
        super().__init__("interview_invites")

    def create(self, data: dict) -> dict | None:
        try:
            res = self._db.table(self._table).insert(data).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"interview invite not created: {e}")
            return None

    def by_token(self, token: str) -> dict | None:
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("token", token).limit(1).execute().data) or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"interview invite lookup failed: {e}")
            return None

    def open_for(self, candidate_id: str) -> dict | None:
        try:
            rows = (self._db.table(self._table).select("*")
                    .eq("candidate_id", candidate_id).is_("chosen_at", "null")
                    .limit(1).execute().data) or []
            return rows[0] if rows else None
        except Exception as e:
            log.warning(f"open invite lookup failed: {e}")
            return None

    def patch(self, invite_id: str, data: dict) -> dict | None:
        try:
            res = self._db.table(self._table).update(data).eq("id", invite_id).execute()
            return res.data[0] if res.data else None
        except Exception as e:
            log.warning(f"interview invite patch failed: {e}")
            return None


class InterviewInviteService:

    def __init__(self) -> None:
        self._invites = InterviewInviteRepository()
        self._cands = CandidateRepository()

    # ── Offering ─────────────────────────────────────────────────────────────

    def offer(self, company_id: str, candidate_id: str, *, times: list,
              duration_minutes: int = 45, note: str = "",
              created_by: str | None = None) -> dict:
        cand = self._cands.get_by_id(candidate_id)
        if not cand or str(cand.get("company_id")) != str(company_id):
            return {"error": "candidate not found"}
        if cand.get("kind") != "human":
            return {"error": "only a person can be offered an interview time"}

        wanted = [t for t in (_parse(x) for x in (times or [])) if t]
        future = [t for t in wanted if t > _now()]
        if not future:
            return {"error": "none of those times are in the future - offer times that "
                             "have not already passed"}

        free, taken, partial = self._filter_busy(company_id, future, duration_minutes)
        if not free:
            return {"error": "every one of those times is already booked here",
                    "clashes": [_iso(t) for t in taken]}

        # One open invitation at a time: two links in an inbox means whichever they click
        # is a coin toss the company then has to honour.
        existing = self._invites.open_for(candidate_id)
        if existing:
            self._invites.patch(existing["id"], {"expires_at": _iso(_now())})

        row = self._invites.create({
            "company_id": company_id, "candidate_id": candidate_id,
            "requisition_id": cand.get("requisition_id"),
            "token": secrets.token_urlsafe(24),
            "options": [_iso(t) for t in free[:MAX_OPTIONS]],
            "duration_minutes": max(15, int(duration_minutes or 45)),
            "note": (note or "")[:500] or None,
            "expires_at": _iso(_now() + timedelta(days=DEFAULT_TTL_DAYS)),
            "created_by": created_by,
        })
        if not row:
            return {"error": "could not create the invitation"}

        out = {"invite": row, "offered": len(row["options"]),
               "path": f"/interview/{row['token']}",
               "dropped_as_busy": [_iso(t) for t in taken]}

        # AND SEND IT. Until now this returned a path and stopped: a booking link existed,
        # the candidate had no way of knowing it, and the stage sat at `screened` looking
        # like scheduling was under way. An invitation nobody receives is not an
        # invitation - it is a row.
        out["sent"] = self._email_invite(company_id, cand, row)
        if not out["sent"]:
            # Never reported as offered-and-waiting. The recruiter has to know the person
            # was not actually asked, because otherwise nobody chases a silence that was
            # never anybody's fault.
            out["needs_sending"] = True
        if partial:
            # Said plainly rather than implied. A clean-looking diary we cannot actually
            # see is how a double booking gets sent out with our name on it.
            out["calendar_note"] = ("These were checked against what this workspace has "
                                    "scheduled here. Anything on a personal calendar is "
                                    "not visible to this check.")
        return out

    def _email_invite(self, company_id: str, cand: dict, row: dict) -> bool:
        """Put the times and the link in front of the candidate. Never raises.

        Returns whether it actually left. The invitation row survives a mail failure -
        the times are still reserved and a person can resend - but the caller must not be
        able to mistake "written" for "sent", which is the whole reason this returns a
        bool rather than firing and forgetting.
        """
        to = ((cand.get("profile") or {}).get("email") or "").strip()
        if not to:
            log.info(f"interview invite {row['id']}: candidate has no email on record")
            return False

        from app.core.config import FRONTEND_URL
        from app.services.social.digest_delivery import reachable

        if not reachable(FRONTEND_URL):
            # A booking link that only resolves on our own server is worse than none: it
            # reaches the candidate, looks like the way in, and opens nothing.
            log.warning(f"interview invite {row['id']}: FRONTEND_URL is {FRONTEND_URL!r} "
                        f"- not sending a link nobody outside can open")
            return False

        zone = None
        try:
            from app.services.hiring.scheduling import HiringSchedulingService

            zone = HiringSchedulingService().get(company_id).get("timezone")
        except Exception as e:
            log.debug(f"interview invite: no recorded zone: {e}")

        company = ""
        try:
            from app.repositories.company_repository import CompanyRepository

            company = (CompanyRepository().get_by_id(company_id) or {}).get("name") or ""
        except Exception as e:
            log.debug(f"interview invite: company name unavailable: {e}")

        role = ""
        try:
            from app.repositories.requisition_repository import RequisitionRepository

            role = (RequisitionRepository().get_by_id(row.get("requisition_id") or "")
                    or {}).get("title") or ""
        except Exception as e:
            log.debug(f"interview invite: role title unavailable: {e}")

        expires = _parse(row.get("expires_at"))
        try:
            from app.core.email import send_interview_invite_email

            coro = send_interview_invite_email(
                to, (cand.get("name") or "there").split()[0], role or "the role",
                company or "the team",
                booking_url=f"{FRONTEND_URL.rstrip('/')}/interview/{row['token']}",
                slots=[self._local(t, zone) for t in (row.get("options") or [])],
                timezone_label=zone or "UTC",
                expires_on=self._local(row.get("expires_at"), zone) if expires else "soon",
                note=row.get("note") or "", candidate_id=str(cand.get("id") or "") or None,
            )
            try:
                return bool(asyncio.run(coro))
            except RuntimeError:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    return bool(pool.submit(asyncio.run, coro).result())
        except Exception as e:
            log.warning(f"interview invite {row['id']}: mail failed: {e}")
            return False

    @staticmethod
    def _local(value, zone: str | None) -> str:
        """A time as the candidate reads it - in the company's zone, never the server's."""
        from zoneinfo import ZoneInfo

        when = _parse(value)
        if not when:
            return str(value)
        try:
            tz = ZoneInfo(zone) if zone else timezone.utc
        except Exception:
            tz = timezone.utc
        return f"{when.astimezone(tz):%a %d %b, %I:%M %p}".replace(" 0", " ")

    def _filter_busy(self, company_id: str, times: list, duration: int):
        """Drop times that clash with something already booked.

        The answer itself lives in `AvailabilityService` - one copy, because Alex now
        needs the same one and two copies of "is this free" drift. This stays as the name
        hiring calls it by.
        """
        from app.services.scheduling.availability_service import AvailabilityService

        return AvailabilityService().filter_busy(company_id, times, duration)

    # ── Choosing ─────────────────────────────────────────────────────────────

    def view(self, token: str) -> dict:
        """What the candidate sees. Never exposes anything but this one invitation."""
        invite = self._invites.by_token(token)
        if not invite:
            return {"error": "not found"}
        if invite.get("chosen_at"):
            return {"status": "booked", "chosen_slot": invite.get("chosen_slot"),
                    "duration_minutes": invite.get("duration_minutes"),
                    "join_url": invite.get("join_url"),
                    "note": invite.get("note")}
        expires = _parse(invite.get("expires_at"))
        if expires and expires < _now():
            return {"status": "expired"}
        return {"status": "open", "options": invite.get("options") or [],
                "duration_minutes": invite.get("duration_minutes"),
                "note": invite.get("note")}

    def choose(self, token: str, slot: str) -> dict:
        invite = self._invites.by_token(token)
        if not invite:
            return {"error": "not found"}
        if invite.get("chosen_at"):
            # Someone clicking twice, or a link opened on two devices. Their existing
            # booking is the answer, not an error.
            return {"status": "booked", "chosen_slot": invite.get("chosen_slot"),
                    "join_url": invite.get("join_url"), "already": True}
        expires = _parse(invite.get("expires_at"))
        if expires and expires < _now():
            return {"error": "this invitation has expired - the team will send new times"}

        chosen = _parse(slot)
        offered = {str(o) for o in (invite.get("options") or [])}
        if not chosen or _iso(chosen) not in offered:
            # Only from what was offered: a time typed into the URL is a meeting nobody
            # agreed to and nobody will be at.
            return {"error": "that time was not one of the options"}

        item_id, google = self._book(invite, chosen)
        self._invites.patch(invite["id"], {
            "chosen_slot": _iso(chosen), "chosen_at": _iso(_now()),
            "calendar_item_id": item_id,
            # Kept on the invitation itself. A candidate who books on Monday and opens the
            # same link on Thursday for the joining details was being shown a confirmation
            # with nothing to join - the address existed only in an email they may never
            # have received.
            "join_url": google.get("hangoutLink"),
            "calendar_link": google.get("htmlLink"),
            "external_event_id": google.get("id")})
        return {"status": "booked", "chosen_slot": _iso(chosen),
                "duration_minutes": invite.get("duration_minutes"),
                # Given back so the confirmation page can show the joining address rather
                # than "we'll email you the link", which is a promise somebody then has to
                # remember to keep.
                "join_url": google.get("hangoutLink"),
                "calendar_link": google.get("htmlLink"),
                "invited_by_google": bool(google.get("id"))}

    def _book(self, invite: dict, chosen: datetime) -> tuple[str | None, dict]:
        """Turn the candidate's choice into a real meeting. Returns (item_id, google).

        The Google event is created HERE rather than when the times were offered, because
        until now there was no time to create it at. This is the moment a video interview
        gets an address: the Meet link is minted with the event, and Google sends the
        invitation to the candidate and whoever is running the round. Offering five slots
        and booking the one they picked is the whole reason this flow exists - it would be
        a strange place to stop and leave them to receive nothing.
        """
        cand = self._cands.get_by_id(invite["candidate_id"]) or {}
        google = self._google_event(invite, cand, chosen)
        try:
            from app.services.scheduling.calendar_service import CalendarService

            item = CalendarService().create_item(invite["company_id"], {
                "title": f"Interview - {cand.get('name') or 'candidate'}",
                "content_type": "event",
                "scheduled_for": _iso(chosen),
                "status": "scheduled",
                "notes": invite.get("note") or "",
                "metadata": {"kind": "interview", "candidate_id": invite["candidate_id"],
                             "requisition_id": invite.get("requisition_id"),
                             "chosen_by": "candidate",
                             "duration_minutes": invite.get("duration_minutes") or 45,
                             "join_url": google.get("hangoutLink")},
                # Already in Google - so the next sync reconciles this row instead of
                # creating a second copy of the same meeting.
                "external_id": google.get("id"),
                "external_link": google.get("htmlLink"),
                "external_hangout_link": google.get("hangoutLink"),
            })
            return (item or {}).get("id"), google
        except Exception as e:
            # The booking is the candidate's; a calendar that would not take it is our
            # problem to fix, not a reason to tell them it did not happen.
            log.warning(f"interview chosen but not put on the calendar: {e}")
            return None, google

    def _google_event(self, invite: dict, cand: dict, chosen: datetime) -> dict:
        """The real event, if this workspace has connected a calendar. Best effort.

        Never raises: the candidate has chosen a time and that choice must survive a
        Google outage. What it must not do is look successful when it is not - the caller
        checks for a link rather than assuming one.
        """
        try:
            from app.services.scheduling.google_calendar_oauth_service import GoogleCalendarOAuthService
            from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService

            company_id = invite["company_id"]
            if not GoogleCalendarOAuthService().connected(company_id):
                return {}
            attendees = [e for e in [(cand.get("profile") or {}).get("email")] if e]
            coro = GoogleCalendarSyncService().create_meeting(
                company_id,
                title=f"Interview - {cand.get('name') or 'candidate'}",
                starts_at=_iso(chosen),
                duration_minutes=int(invite.get("duration_minutes") or 45),
                description=invite.get("note") or "",
                attendees=attendees, video=True)
            try:
                return asyncio.run(coro)
            except RuntimeError:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    return pool.submit(asyncio.run, coro).result()
        except Exception as e:
            log.warning(f"google event for chosen interview slot failed: {e}")
            return {}
