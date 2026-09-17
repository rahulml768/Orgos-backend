"""Keeping one diary in two places.

Sync is the part of an integration that looks trivial and is not, because every naive
version fails the same three ways:

  * **It duplicates.** A retry, a second tab, two cron ticks overlapping - anything that
    runs the sync twice writes every meeting twice unless a row is identified by the
    provider's id rather than by its title and time. That identity is the unique index in
    migration 080, and `external_id` is the join key everything here turns on.
  * **It echoes.** An event pulled from Google, then pushed back to Google, becomes two
    events; the copy comes back on the next pull and becomes four. Rows carrying an
    `external_source` are never pushed - that single rule is what stops the loop.
  * **It overwrites the wrong side.** Both calendars can change between syncs. Google's
    copy wins for events that came from Google (it is where they are edited), ours wins
    for events we created - and neither is decided by whichever ran last.

What crosses which way is also deliberate. Everything in the connected Google calendar
comes IN, because the point of connecting is to see the diary you actually keep. Only real
MEETINGS go OUT - an interview, a call. A content slot is not a meeting, and a working
diary filled with "Instagram post, 3pm" is a sync somebody turns off in a week. Companies
that do want them can say so (`push_content_slots`).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx

from app.core.logger import get_logger
from app.repositories.calendar_repository import CalendarRepository
from app.repositories.integration_repository import IntegrationRepository
from app.services.scheduling.google_calendar_oauth_service import PROVIDER, GoogleCalendarOAuthService

log = get_logger(__name__)

_API = "https://www.googleapis.com/calendar/v3"

#: How much diary to hold. Far enough back to explain last week, far enough forward to
#: plan the quarter - and bounded, because "all of it" means paging through a decade of
#: somebody's recurring stand-ups every time they press Sync.
PAST_DAYS = 30
FUTURE_DAYS = 120
MAX_EVENTS = 500

#: Our rows that are real meetings. Content slots join only when the company asks.
MEETING_TYPES = ("event",)
CONTENT_TYPES = ("post", "email", "campaign", "blog", "other")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _parse(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


class GoogleCalendarSyncService:

    def __init__(self):
        self._oauth = GoogleCalendarOAuthService()
        self._items = CalendarRepository()
        self._integrations = IntegrationRepository()

    # ── The whole round trip ─────────────────────────────────────────────────

    async def sync(self, company_id: str, *, direction: str = "both") -> dict:
        """Pull the diary in, push our meetings out, and say exactly what moved."""
        token = await self._oauth.access_token(company_id)
        if not token:
            # Two different situations wearing one error until now: never connected, and
            # connected-but-Google-stopped-honouring-it. Only the second one is fixed by
            # pressing Reconnect, so only the second one should say that.
            status = self._oauth.status(company_id)
            if status.get("needs_reconnect") or status.get("connected"):
                return {"error": "Google stopped honouring this connection - reconnect to "
                                 "continue" + (f" ({status['reconnect_reason']})"
                                               if status.get("reconnect_reason") else ""),
                        "code": "NEEDS_RECONNECT"}
            return {"error": "Google Calendar is not connected", "code": "NOT_CONNECTED"}

        config = (self._integrations.get_by_company_and_provider(company_id, PROVIDER)
                  or {}).get("config") or {}
        calendar_id = config.get("calendar_id") or "primary"
        window_start = _now() - timedelta(days=PAST_DAYS)
        window_end = _now() + timedelta(days=FUTURE_DAYS)

        result = {"pulled": 0, "updated": 0, "pushed": 0, "skipped": 0, "errors": []}
        async with httpx.AsyncClient(timeout=45) as client:
            headers = {"Authorization": f"Bearer {token}"}
            if direction in ("both", "in"):
                result.update(await self._pull(client, headers, company_id, calendar_id,
                                               window_start, window_end))
            if direction in ("both", "out"):
                pushed = await self._push(client, headers, company_id, calendar_id,
                                          window_start, window_end,
                                          include_content=bool(config.get("push_content_slots")))
                result["pushed"] = pushed["pushed"]
                result["errors"] += pushed["errors"]

        stamp = _iso(_now())
        self._integrations.merge_config(company_id, PROVIDER, {
            "last_synced_at": stamp,
            "last_sync": {k: v for k, v in result.items() if k != "errors"},
        })
        result["synced_at"] = stamp
        return result

    # ── Google → us ──────────────────────────────────────────────────────────

    async def _pull(self, client, headers, company_id: str, calendar_id: str,
                    start: datetime, end: datetime) -> dict:
        pulled = updated = 0
        errors: list[str] = []
        page_token = None
        seen = 0

        while True:
            params = {
                "timeMin": _iso(start), "timeMax": _iso(end),
                # Recurring events arrive as their individual occurrences rather than a
                # rule we would have to expand ourselves - the diary shows Tuesday's
                # stand-up on Tuesday, which is the only useful answer.
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": 250,
                # Cancellations arrive as status=cancelled rows, and we need them: an
                # interview that was called off must disappear here too.
                "showDeleted": "true",
            }
            if page_token:
                params["pageToken"] = page_token
            r = await client.get(f"{_API}/calendars/{calendar_id}/events",
                                 headers=headers, params=params)
            if r.status_code != 200:
                errors.append(f"pull failed ({r.status_code}): {r.text[:160]}")
                break
            body = r.json() or {}
            for event in body.get("items") or []:
                try:
                    outcome = self._absorb(company_id, calendar_id, event)
                except Exception as e:
                    log.warning(f"calendar absorb failed for {event.get('id')}: {e}")
                    continue
                pulled += 1 if outcome == "created" else 0
                updated += 1 if outcome == "updated" else 0
            seen += len(body.get("items") or [])
            page_token = body.get("nextPageToken")
            if not page_token or seen >= MAX_EVENTS:
                break

        return {"pulled": pulled, "updated": updated, "errors": errors}

    def _absorb(self, company_id: str, calendar_id: str, event: dict) -> str:
        """One Google event, as one of our rows. Returns created | updated | skipped."""
        external_id = event.get("id")
        if not external_id:
            return "skipped"
        existing = self._items.get_by_external(company_id, "google", external_id)

        if event.get("status") == "cancelled":
            # Deleted in Google means gone here. Keeping it would show a meeting that is
            # not happening, which is worse than showing nothing.
            if existing:
                self._items.delete_item(existing["id"], company_id)
                return "updated"
            return "skipped"

        start = ((event.get("start") or {}).get("dateTime")
                 or (event.get("start") or {}).get("date"))
        # Google tells us when the meeting ENDS and we used to throw it away, keeping only
        # the start. Anything downstream that needed a finish time had to invent one, so a
        # fifteen-minute standup and a three-hour workshop were indistinguishable - and the
        # meeting follow-up would arrive while the founder was still in the room.
        end = ((event.get("end") or {}).get("dateTime")
               or (event.get("end") or {}).get("date"))
        record = {
            "company_id": company_id,
            "title": (event.get("summary") or "(no title)")[:300],
            "content_type": "event",
            "status": "scheduled",
            "scheduled_at": start,
            "body": (event.get("description") or "")[:5000] or None,
            "external_source": "google",
            "external_id": external_id,
            "external_calendar_id": calendar_id,
            "external_link": event.get("htmlLink"),
            "external_hangout_link": event.get("hangoutLink"),
            "external_updated_at": event.get("updated"),
            "external_synced_at": _iso(_now()),
            "metadata": {
                "attendees": [a.get("email") for a in (event.get("attendees") or [])
                              if a.get("email")][:25],
                # WHETHER THEY ARE ACTUALLY COMING, which the list above cannot say. It was
                # dropped, so an invitation somebody declined looked identical to one they
                # accepted - the meeting stayed in the diary, nothing offered them another
                # time, and the first anyone knew was an empty call. Google says
                # needsAction | declined | tentative | accepted.
                "attendee_status": {a["email"]: a.get("responseStatus") or "needsAction"
                                    for a in (event.get("attendees") or [])
                                    if a.get("email")},
                "organizer": (event.get("organizer") or {}).get("email"),
                "location": event.get("location"),
                "all_day": bool((event.get("start") or {}).get("date")),
                "ends_at": end,
            },
        }

        if not existing:
            return "created" if self._items.create_item(record) else "skipped"

        # Google's copy wins for Google's events - that is where they are edited. Skipping
        # unchanged ones keeps a re-sync from touching every row it has ever seen.
        if (existing.get("external_updated_at") or "") == (event.get("updated") or ""):
            return "skipped"
        record.pop("company_id", None)
        self._items.update_item(existing["id"], company_id, record)
        return "updated"

    # ── Us → Google ──────────────────────────────────────────────────────────

    async def _push(self, client, headers, company_id: str, calendar_id: str,
                    start: datetime, end: datetime, *, include_content: bool) -> dict:
        types = MEETING_TYPES + (CONTENT_TYPES if include_content else ())
        rows = self._items.list_pushable(company_id, _iso(start), _iso(end), types)
        pushed = 0
        errors: list[str] = []

        for row in rows:
            if row.get("external_id"):
                continue                       # already has a copy over there
            when = _parse(row.get("scheduled_at"))
            if not when:
                continue                       # an unscheduled draft is not a meeting
            try:
                created = await self._create_event(client, headers, calendar_id, row, when)
            except Exception as e:
                errors.append(f"{row.get('title')}: {e}")
                continue
            if created.get("error"):
                errors.append(f"{row.get('title')}: {created['error']}")
                continue
            self._items.update_item(row["id"], company_id, {
                "external_id": created["id"],
                "external_calendar_id": calendar_id,
                "external_link": created.get("htmlLink"),
                "external_hangout_link": created.get("hangoutLink"),
                "external_synced_at": _iso(_now()),
            })
            pushed += 1
        return {"pushed": pushed, "errors": errors}

    async def _create_event(self, client, headers, calendar_id: str, row: dict,
                            when: datetime) -> dict:
        """Write one of our meetings into Google - with a Meet link where it needs one.

        The link is requested in the same call that creates the event, because that is the
        only way Google mints one: there is no "add a Meet link" afterwards without an
        update carrying the same conferenceData, and an interview created without it is a
        video call with no address.
        """
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        minutes = int(meta.get("duration_minutes") or 45)
        body = {
            "summary": row.get("title") or "Meeting",
            "description": row.get("body") or None,
            "start": {"dateTime": _iso(when)},
            "end": {"dateTime": _iso(when + timedelta(minutes=minutes))},
            # Where a row came from, in a place a person reading the Google event can see.
            "source": {"title": "OrgOS", "url": "https://orgos.app"},
            "extendedProperties": {"private": {"orgos_item_id": str(row.get("id"))}},
        }
        attendees = [e for e in (meta.get("attendees") or []) if e]
        if attendees:
            body["attendees"] = [{"email": e} for e in attendees[:25]]

        params: dict = {}
        wants_meet = bool(meta.get("video") or meta.get("kind") == "interview"
                          or meta.get("calendar_required"))
        if wants_meet:
            body["conferenceData"] = {"createRequest": {
                "requestId": f"orgos-{row.get('id')}",
                "conferenceSolutionKey": {"type": "hangoutsMeet"},
            }}
            params["conferenceDataVersion"] = 1
        if attendees:
            # Without this Google creates the event and tells nobody, which looks identical
            # to a working integration right up until the candidate does not turn up.
            params["sendUpdates"] = "all"

        r = await client.post(f"{_API}/calendars/{calendar_id}/events",
                              headers=headers, params=params, json=body)
        if r.status_code not in (200, 201):
            return {"error": f"{r.status_code}: {r.text[:160]}"}
        event = r.json() or {}
        return {"id": event.get("id"), "htmlLink": event.get("htmlLink"),
                "hangoutLink": event.get("hangoutLink")}

    async def create_meeting(self, company_id: str, *, title: str, starts_at: str,
                             duration_minutes: int = 45, description: str = "",
                             attendees: list | None = None, video: bool = True) -> dict:
        """One meeting into Google now, rather than waiting for the next sync.

        Used by the flows where the link is the point - an interview is booked and the
        invitation has to carry a joinable address, not a promise of one later.
        """
        token = await self._oauth.access_token(company_id)
        if not token:
            return {"error": "Google Calendar is not connected", "code": "NOT_CONNECTED"}
        when = _parse(starts_at)
        if not when:
            return {"error": f"'{starts_at}' is not a time I can read"}
        config = (self._integrations.get_by_company_and_provider(company_id, PROVIDER)
                  or {}).get("config") or {}
        row = {"id": f"adhoc-{int(_now().timestamp())}", "title": title,
               "body": description,
               "metadata": {"duration_minutes": duration_minutes, "video": video,
                            "attendees": attendees or []}}
        async with httpx.AsyncClient(timeout=45) as client:
            created = await self._create_event(
                client, {"Authorization": f"Bearer {token}"},
                config.get("calendar_id") or "primary", row, when)
        return created

    # ── When they are not free ───────────────────────────────────────────────

    async def busy_windows(self, company_id: str, start: str, end: str) -> dict:
        """Google's own answer to "when is this diary taken", for one window.

        NOT read from our mirror, and the difference is the whole point. The mirror is
        exactly as fresh as the last sync, so a meeting made in the Google UI ten minutes
        ago is invisible to it - and that is precisely the meeting a double-booking lands
        on top of. freeBusy is asked at the moment somebody is about to be offered a time.

        It also answers for a calendar we cannot read the contents of. A founder whose
        diary is mostly private events still gets their real busy blocks back, without
        this ever seeing what any of them are.

        Returns {"busy": [(start, end), ...]} or {"error", "code"} - never an empty list
        on failure. "nothing is booked" and "could not ask" must not look the same to a
        caller about to offer somebody a time, which is the mistake that sends out a clash
        with our name on it.
        """
        token = await self._oauth.access_token(company_id)
        if not token:
            status = self._oauth.status(company_id)
            if status.get("needs_reconnect") or status.get("connected"):
                return {"error": "Google stopped honouring this connection - reconnect to "
                                 "continue", "code": "NEEDS_RECONNECT"}
            return {"error": "Google Calendar is not connected", "code": "NOT_CONNECTED"}

        config = (self._integrations.get_by_company_and_provider(company_id, PROVIDER)
                  or {}).get("config") or {}
        calendar_id = config.get("calendar_id") or "primary"
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                r = await client.post(
                    f"{_API}/freeBusy",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"timeMin": start, "timeMax": end,
                          "items": [{"id": calendar_id}]},
                )
        except Exception as e:
            return {"error": f"could not reach Google: {e}", "code": "FREEBUSY_FAILED"}

        if r.status_code != 200:
            return {"error": f"{r.status_code}: {r.text[:160]}", "code": "FREEBUSY_FAILED"}

        cal = ((r.json() or {}).get("calendars") or {}).get(calendar_id)
        if not isinstance(cal, dict):
            return {"error": "Google omitted the requested calendar.", "code": "FREEBUSY_FAILED"}
        if cal.get("errors"):
            # Google answers 200 with a per-calendar error - a calendar the grant no longer
            # covers, most often. Reported as a failure rather than as an empty diary.
            reason = (cal["errors"][0] or {}).get("reason") or "unavailable"
            return {"error": f"Google could not read '{calendar_id}': {reason}",
                    "code": "FREEBUSY_FAILED"}

        if not isinstance(cal.get("busy"), list):
            return {"error": "Google returned no valid busy list.", "code": "FREEBUSY_FAILED"}
        windows = []
        for block in cal.get("busy") or []:
            first, last = _parse(block.get("start")), _parse(block.get("end"))
            if not first or not last or last <= first:
                return {"error": "Google returned an invalid busy interval.", "code": "FREEBUSY_FAILED"}
            windows.append((first, last))
        return {"busy": windows}

    def busy_windows_sync(self, company_id: str, start: str, end: str) -> dict:
        """`busy_windows` from synchronous code, wherever that code is running.

        The scheduling callers are sync and are reached both from a plain request and from
        inside a streamed turn that already owns a loop - so neither `asyncio.run` alone
        nor `await` alone is enough. Kept here, once, rather than at each call site.
        """
        import asyncio

        coro = self.busy_windows(company_id, start, end)
        try:
            return asyncio.run(coro)
        except RuntimeError:
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, coro).result()

    # ── Taking one back out ──────────────────────────────────────────────────

    async def cancel_event(self, company_id: str, external_id: str, *,
                           notify: bool = True) -> dict:
        """Delete one event from Google, and tell the people who were coming.

        `notify` is True by default and should almost never be False. Deleting a meeting
        without `sendUpdates=all` removes it from the organiser's diary and leaves it
        sitting in everybody else's - they turn up to a call nobody joins, which is worse
        than the clash the cancellation was meant to fix.

        A 404 or 410 is reported as success: the event is not there, which is the state
        the caller wanted. Anything else is a real failure and says so, because a
        cancellation believed to have happened is how somebody gets stood up.
        """
        token = await self._oauth.access_token(company_id)
        if not token:
            return {"error": "Google Calendar is not connected", "code": "NOT_CONNECTED"}
        config = (self._integrations.get_by_company_and_provider(company_id, PROVIDER)
                  or {}).get("config") or {}
        calendar_id = config.get("calendar_id") or "primary"
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                r = await client.delete(
                    f"{_API}/calendars/{calendar_id}/events/{external_id}",
                    headers={"Authorization": f"Bearer {token}"},
                    params={"sendUpdates": "all" if notify else "none"})
        except Exception as e:
            return {"error": f"could not reach Google: {e}", "code": "CANCEL_FAILED"}

        if r.status_code in (200, 204, 404, 410):
            return {"cancelled": True, "already_gone": r.status_code in (404, 410),
                    "notified": notify}
        return {"error": f"{r.status_code}: {r.text[:160]}", "code": "CANCEL_FAILED"}

    # ── Disconnect ───────────────────────────────────────────────────────────

    async def disconnect(self, company_id: str) -> dict:
        """Give the grant back, and take Google's diary back out of ours.

        Two different things happen to two different kinds of row, and the difference
        matters more than the button suggests:

          * Rows that came FROM Google are deleted here. They were mirrors; without the
            connection they are a frozen copy of a diary that keeps moving, and a stale
            meeting shown as real is worse than one not shown at all.
          * Meetings WE created and pushed there stay in Google. Other people have them in
            their calendars and some have accepted them; deleting somebody's interview out
            of their diary because an admin disconnected an integration would be a
            destruction of real arrangements, not a cleanup. We only forget our claim to
            edit them.
        """
        revoked = await self._oauth.revoke(company_id)
        removed = self._items.delete_by_source(company_id, "google")
        unlinked = self._items.clear_external_link(company_id, "google")
        log.info(f"google calendar disconnected for {company_id}: "
                 f"{removed} mirrors removed, {unlinked} pushed events unlinked")
        return {
            "disconnected": True,
            "imported_events_removed": removed,
            "pushed_events_left_in_google": unlinked,
            **revoked,
            "note": ("Events this workspace created were left in your Google Calendar - "
                     "other people already have them. Only the copies we imported were "
                     "removed from here."),
        }
