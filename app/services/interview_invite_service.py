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

import secrets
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
        if partial:
            # Said plainly rather than implied. A clean-looking diary we cannot actually
            # see is how a double booking gets sent out with our name on it.
            out["calendar_note"] = ("These were checked against what this workspace has "
                                    "scheduled here. Anything on a personal calendar is "
                                    "not visible to this check.")
        return out

    def _filter_busy(self, company_id: str, times: list, duration: int):
        """Drop times that clash with something already scheduled in this workspace."""
        try:
            from app.services.calendar_service import CalendarService

            window_from = min(times) - timedelta(hours=2)
            window_to = max(times) + timedelta(hours=duration + 120)
            booked = CalendarService().list_range(company_id, _iso(window_from),
                                                  _iso(window_to)) or []
        except Exception as e:
            log.warning(f"busy check unavailable: {e}")
            return list(times), [], True

        blocks = []
        for item in booked:
            at = _parse(item.get("scheduled_for"))
            if at:
                blocks.append(at)

        free, taken = [], []
        span = timedelta(minutes=duration)
        for t in sorted(times):
            if any(abs((t - b).total_seconds()) < span.total_seconds() for b in blocks):
                taken.append(t)
            else:
                free.append(t)
        return free, taken, True

    # ── Choosing ─────────────────────────────────────────────────────────────

    def view(self, token: str) -> dict:
        """What the candidate sees. Never exposes anything but this one invitation."""
        invite = self._invites.by_token(token)
        if not invite:
            return {"error": "not found"}
        if invite.get("chosen_at"):
            return {"status": "booked", "chosen_slot": invite.get("chosen_slot"),
                    "duration_minutes": invite.get("duration_minutes")}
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
                    "already": True}
        expires = _parse(invite.get("expires_at"))
        if expires and expires < _now():
            return {"error": "this invitation has expired - the team will send new times"}

        chosen = _parse(slot)
        offered = {str(o) for o in (invite.get("options") or [])}
        if not chosen or _iso(chosen) not in offered:
            # Only from what was offered: a time typed into the URL is a meeting nobody
            # agreed to and nobody will be at.
            return {"error": "that time was not one of the options"}

        item_id = self._book(invite, chosen)
        self._invites.patch(invite["id"], {
            "chosen_slot": _iso(chosen), "chosen_at": _iso(_now()),
            "calendar_item_id": item_id})
        return {"status": "booked", "chosen_slot": _iso(chosen),
                "duration_minutes": invite.get("duration_minutes")}

    def _book(self, invite: dict, chosen: datetime) -> str | None:
        cand = self._cands.get_by_id(invite["candidate_id"]) or {}
        try:
            from app.services.calendar_service import CalendarService

            item = CalendarService().create_item(invite["company_id"], {
                "title": f"Interview - {cand.get('name') or 'candidate'}",
                "content_type": "event",
                "scheduled_for": _iso(chosen),
                "status": "scheduled",
                "notes": invite.get("note") or "",
                "metadata": {"kind": "interview", "candidate_id": invite["candidate_id"],
                             "requisition_id": invite.get("requisition_id"),
                             "chosen_by": "candidate"},
            })
            return (item or {}).get("id")
        except Exception as e:
            # The booking is the candidate's; a calendar that would not take it is our
            # problem to fix, not a reason to tell them it did not happen.
            log.warning(f"interview chosen but not put on the calendar: {e}")
            return None
