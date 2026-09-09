"""They said no to the time, not to the meeting.

The clearest signal the calendar has, and the product could not see it: `responseStatus`
was dropped on sync, so a meeting somebody had already turned down looked exactly like one
they had accepted. The hour stayed blocked and the first anyone knew was an empty call.

What the tests defend is the boundary of what this may settle on its own. One guest who
declined has one sensible answer - the meeting is over, offer them another time. Two guests
and one decline does not: it depends on who declined, which is not a fact the calendar
holds, so it goes to a person untouched.
"""

from datetime import datetime, timedelta, timezone

from app.services.scheduling.declined_invite_service import DeclinedInviteService

SOON = datetime.now(timezone.utc) + timedelta(days=3)


def _row(status, *, title="Intro call", ext="g1", when=None):
    return {"id": f"i-{title}", "title": title, "content_type": "event",
            "scheduled_at": (when or SOON).isoformat(), "external_id": ext,
            "metadata": {"attendees": list(status), "attendee_status": status,
                         "duration_minutes": 30}}


class _Avail:
    def __init__(self, error=None):
        self._error = error
        self.asked = {}

    def open_slots(self, company_id, **kw):
        self.asked.update(kw)
        if self._error:
            return self._error
        return {"slots": [(SOON + timedelta(days=1)).isoformat()],
                "timezone": "Asia/Kolkata", "calendar_checked": True}


class _Requests:
    def __init__(self, existing=()):
        self.opened, self.existing = [], set(existing)

    def open_for(self, company_id, email):
        return {"id": "x"} if email in self.existing else None

    def open(self, company_id, **kw):
        self.opened.append(kw)
        return {"id": "sr1"}


def _svc(monkeypatch, rows, *, cancel_ok=True, avail=None, requests=None, marked=()):
    import app.repositories.scheduling_request_repository as req_mod
    import app.services.scheduling.calendar_service as cal_mod
    import app.services.scheduling.google_calendar_sync_service as sync_mod

    cancelled, deleted, told = [], [], []

    class Cal:
        def list_range(self, company_id, start, end):
            return list(rows)

        def delete_item(self, company_id, item_id):
            deleted.append(item_id)

    class Sync:
        async def sync(self, company_id, *, direction="both"):
            return {"pulled": 0, "updated": 0, "errors": []}

        async def cancel_event(self, company_id, external_id, *, notify=True):
            cancelled.append((external_id, notify))
            return ({"cancelled": True} if cancel_ok
                    else {"error": "403", "code": "CANCEL_FAILED"})

    reqs = requests or _Requests()
    monkeypatch.setattr(cal_mod, "CalendarService", Cal)
    monkeypatch.setattr(sync_mod, "GoogleCalendarSyncService", Sync)
    monkeypatch.setattr(req_mod, "SchedulingRequestRepository", lambda: reqs)

    svc = DeclinedInviteService.__new__(DeclinedInviteService)
    svc._avail = avail or _Avail()
    svc._memory = None
    svc._marked = lambda cid: (None if marked is None else set(marked))
    svc._mark = lambda cid, key: None
    svc._tell = lambda cid, row, line: told.append(line)
    return svc, reqs, cancelled, deleted, told


# ── Finding them at all ──────────────────────────────────────────────────────

def test_a_decline_is_seen(monkeypatch):
    svc, *_ = _svc(monkeypatch, [_row({"guest@acme.com": "declined"})])
    assert len(svc._declined("co1")) == 1


def test_an_accepted_meeting_is_left_alone(monkeypatch):
    svc, *_ = _svc(monkeypatch, [_row({"guest@acme.com": "accepted"}),
                                 _row({"g2@acme.com": "needsAction", "title": "x"})])
    assert svc._declined("co1") == []


def test_rows_written_before_status_was_captured_are_ignored(monkeypatch):
    """No `attendee_status` means we do not know, which is not the same as declined."""
    row = _row({"guest@acme.com": "declined"})
    row["metadata"].pop("attendee_status")
    svc, *_ = _svc(monkeypatch, [row])
    assert svc._declined("co1") == []


def test_content_slots_are_not_meetings(monkeypatch):
    row = _row({"guest@acme.com": "declined"})
    row["content_type"] = "post"
    svc, *_ = _svc(monkeypatch, [row])
    assert svc._declined("co1") == []


# ── The one case it settles ──────────────────────────────────────────────────

def test_the_only_guest_declining_ends_the_meeting(monkeypatch):
    svc, reqs, cancelled, deleted, told = _svc(
        monkeypatch, [_row({"guest@acme.com": "declined"})])
    assert svc.handle("co1", _row({"guest@acme.com": "declined"})) == "reoffered"

    assert cancelled == [("g1", False)]      # they already know - no second notice
    assert reqs.opened[0]["contact_email"] == "guest@acme.com"


def test_the_new_times_start_after_the_one_they_turned_down(monkeypatch):
    """Offering the slot they just declined back to them is not a new offer."""
    avail = _Avail()
    svc, *_ = _svc(monkeypatch, [], avail=avail)
    svc.handle("co1", _row({"guest@acme.com": "declined"}))

    assert avail.asked["earliest"] > SOON.isoformat()


def test_the_new_offer_says_why_it_exists(monkeypatch):
    svc, reqs, *_ = _svc(monkeypatch, [])
    svc.handle("co1", _row({"guest@acme.com": "declined"}))

    assert "doesn't work for you" in reqs.opened[0]["opening_note"]


def test_the_founder_is_told(monkeypatch):
    svc, _, _, _, told = _svc(monkeypatch, [])
    svc.handle("co1", _row({"guest@acme.com": "declined"}))

    assert "declined" in told[0] and "new times ready" in told[0]


# ── What it refuses to settle ────────────────────────────────────────────────

def test_one_decline_among_several_guests_goes_to_a_person(monkeypatch):
    """Whether it still goes ahead depends on WHO declined - not a calendar fact."""
    status = {"a@acme.com": "declined", "b@acme.com": "accepted"}
    svc, reqs, cancelled, _, told = _svc(monkeypatch, [])

    assert svc.handle("co1", _row(status)) == "handed_back"
    assert cancelled == [] and reqs.opened == []
    assert "still on it" in told[0]


def test_nothing_free_to_offer_hands_back(monkeypatch):
    svc, reqs, _, _, told = _svc(
        monkeypatch, [], avail=_Avail(error={"error": "all busy", "code": "ALL_BUSY"}))

    assert svc.handle("co1", _row({"guest@acme.com": "declined"})) == "handed_back"
    assert "nothing free to offer" in told[0]


def test_somebody_already_mid_conversation_is_not_offered_twice(monkeypatch):
    svc, reqs, *_ = _svc(monkeypatch, [], requests=_Requests(existing=["guest@acme.com"]))

    assert svc.handle("co1", _row({"guest@acme.com": "declined"})) == "handed_back"
    assert reqs.opened == []


def test_a_cancellation_google_refused_still_re_offers(monkeypatch):
    """They are not coming either way - the person still needs a time."""
    svc, reqs, _, deleted, told = _svc(monkeypatch, [], cancel_ok=False)

    assert svc.handle("co1", _row({"guest@acme.com": "declined"})) == "reoffered"
    assert deleted == []                       # left here, since Google still holds it
    assert "Google would not take" in told[0]


def test_unreadable_markers_stop_everything(monkeypatch):
    """Acting twice means cancelling a meeting twice and offering the same times twice."""
    svc, reqs, cancelled, *_ = _svc(
        monkeypatch, [_row({"guest@acme.com": "declined"})], marked=None)
    out = svc.sweep("co1")

    assert out["reoffered"] == 0 and cancelled == []


def test_a_meeting_already_handled_is_not_handled_again(monkeypatch):
    row = _row({"guest@acme.com": "declined"})
    svc, reqs, cancelled, *_ = _svc(monkeypatch, [row], marked=[row["id"]])
    out = svc.sweep("co1")

    assert out["reoffered"] == 0 and cancelled == []


def test_the_automatic_pass_refreshes_google_before_looking_for_declines(monkeypatch):
    """A decline lives in Google first; a stale mirror cannot drive automation."""
    import app.services.scheduling.google_calendar_sync_service as sync_mod

    calls = []
    row = _row({"guest@acme.com": "declined"})
    svc, *_ = _svc(monkeypatch, [row])

    class Sync:
        async def sync(self, company_id, *, direction="both"):
            calls.append((company_id, direction))
            return {"pulled": 0, "updated": 1, "errors": []}

        async def cancel_event(self, company_id, external_id, *, notify=True):
            return {"cancelled": True}

    monkeypatch.setattr(sync_mod, "GoogleCalendarSyncService", Sync)
    svc.sweep("co1")

    assert calls == [("co1", "in")]


# ── The sync change this rests on ────────────────────────────────────────────

def test_sync_now_records_whether_they_are_coming():
    import inspect

    from app.services.scheduling.google_calendar_sync_service import GoogleCalendarSyncService

    src = inspect.getsource(GoogleCalendarSyncService._absorb)
    assert "attendee_status" in src and "responseStatus" in src
