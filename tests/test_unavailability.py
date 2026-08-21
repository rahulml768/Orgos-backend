"""Being away, and what that does to everybody who had time with you.

"I'm out Thursday and Friday" is four jobs, and doing three of them is worse than doing
none: a meeting cancelled in the founder's diary and left in everybody else's is a person
sitting on a call alone.

The tests are mostly about the two things that make this safe to have at all - that it
PLANS before it acts, and that nobody is ever silently dropped. It is the widest-reaching
thing in the product: one call touches everyone the founder was due to see, and a mistake
is not one wrong email but a day of them.
"""

from datetime import datetime, timedelta, timezone

from app.agents.ceo.agent import CeoAgent
from app.services.scheduling.unavailability_service import UnavailabilityService

THU = datetime(2026, 8, 20, 4, 30, tzinfo=timezone.utc)      # 10:00 IST
FRI = THU + timedelta(days=1)
SAT = THU + timedelta(days=2)


def _row(when, title, *, attendees=None, ctype="event", ext="g1"):
    return {"id": f"i-{title}", "title": title, "content_type": ctype,
            "scheduled_at": when.isoformat(), "external_id": ext,
            "metadata": {"attendees": attendees or [], "duration_minutes": 30}}


class _Requests:
    def __init__(self, existing=None):
        self.opened, self.existing = [], set(existing or [])

    def open_for(self, company_id, email):
        return {"id": "x"} if email in self.existing else None

    def open(self, company_id, **kw):
        self.opened.append(kw)
        return {"id": f"sr{len(self.opened)}"}


class _Avail:
    def __init__(self, error=None):
        self._error = error

    def open_slots(self, company_id, **kw):
        if self._error:
            return self._error
        return {"slots": [SAT.isoformat()], "timezone": "Asia/Kolkata",
                "calendar_checked": True}


def _svc(monkeypatch, rows, *, cancel_ok=True, requests=None, avail=None):
    import app.repositories.scheduling_request_repository as req_mod
    import app.services.scheduling.calendar_service as cal_mod
    import app.services.scheduling.google_calendar_sync_service as sync_mod

    deleted, cancelled = [], []

    class Cal:
        def list_range(self, company_id, start, end):
            return list(rows)

        def delete_item(self, company_id, item_id):
            deleted.append(item_id)

    class Sync:
        async def cancel_event(self, company_id, external_id, *, notify=True):
            cancelled.append((external_id, notify))
            return ({"cancelled": True, "notified": notify} if cancel_ok
                    else {"error": "403", "code": "CANCEL_FAILED"})

    reqs = requests or _Requests()
    monkeypatch.setattr(cal_mod, "CalendarService", Cal)
    monkeypatch.setattr(sync_mod, "GoogleCalendarSyncService", Sync)
    monkeypatch.setattr(req_mod, "SchedulingRequestRepository", lambda: reqs)
    svc = UnavailabilityService(avail=avail or _Avail())
    monkeypatch.setattr(UnavailabilityService, "_zone",
                        staticmethod(lambda company_id, zone: timezone.utc))
    return svc, reqs, deleted, cancelled


DAYS = ["2026-08-20", "2026-08-21"]


# ── Planning ─────────────────────────────────────────────────────────────────

def test_a_plan_changes_nothing(monkeypatch):
    svc, reqs, deleted, cancelled = _svc(
        monkeypatch, [_row(THU, "Board call", attendees=["a@x.com"])])
    out = svc.plan("co1", DAYS)

    assert out["count"] == 1
    assert deleted == [] and cancelled == [] and reqs.opened == []


def test_meetings_outside_those_days_are_left_alone(monkeypatch):
    svc, _, _, _ = _svc(monkeypatch, [_row(SAT, "Saturday thing")])
    assert svc.plan("co1", DAYS)["count"] == 0


def test_content_slots_are_not_meetings(monkeypatch):
    """Nobody is coming to a scheduled Instagram post."""
    svc, _, _, _ = _svc(monkeypatch, [_row(THU, "LinkedIn post", ctype="post")])
    assert svc.plan("co1", DAYS)["count"] == 0


def test_who_is_coming_decides_what_happens_to_it(monkeypatch):
    svc, _, _, _ = _svc(monkeypatch, [
        _row(THU, "Board call", attendees=["a@x.com"]),
        _row(FRI, "Focus time"),
    ])
    by_title = {a["title"]: a["action"] for a in svc.plan("co1", DAYS)["affected"]}

    assert by_title == {"Board call": "reschedule", "Focus time": "clear"}


def test_too_many_meetings_stops_rather_than_truncates(monkeypatch):
    """Acting on the first fifteen of thirty is the version they think is handled."""
    rows = [_row(THU, f"m{i}", attendees=["a@x.com"], ext=f"g{i}") for i in range(20)]
    svc, _, deleted, cancelled = _svc(monkeypatch, rows)
    out = svc.plan("co1", DAYS)

    assert out["code"] == "TOO_MANY"
    assert out["count"] == 20
    assert deleted == [] and cancelled == []


def test_an_unreadable_diary_is_not_an_empty_one(monkeypatch):
    import app.services.scheduling.calendar_service as cal_mod

    class Broken:
        def list_range(self, *a, **k):
            raise RuntimeError("down")

    svc, _, _, _ = _svc(monkeypatch, [])
    monkeypatch.setattr(cal_mod, "CalendarService", Broken)

    assert svc.plan("co1", DAYS)["code"] == "CALENDAR_UNREADABLE"


def test_dates_it_cannot_read_are_refused(monkeypatch):
    svc, _, _, _ = _svc(monkeypatch, [])
    assert svc.plan("co1", ["thursday"])["code"] == "NO_DATES"


# ── Applying ─────────────────────────────────────────────────────────────────

def test_people_are_told_and_blocks_are_not(monkeypatch):
    """sendUpdates matters only where somebody is expecting to turn up."""
    svc, reqs, deleted, cancelled = _svc(monkeypatch, [
        _row(THU, "Board call", attendees=["a@x.com"], ext="gA"),
        _row(FRI, "Focus time", ext="gB"),
    ])
    out = svc.apply("co1", DAYS)

    assert dict(cancelled) == {"gA": True, "gB": False}
    assert out["reoffered"] == ["Board call"]
    assert out["cleared"] == ["Focus time"]


def test_the_people_who_were_coming_get_new_times(monkeypatch):
    svc, reqs, _, _ = _svc(monkeypatch,
                           [_row(THU, "Board call", attendees=["a@x.com"])])
    svc.apply("co1", DAYS)

    assert reqs.opened[0]["contact_email"] == "a@x.com"
    assert reqs.opened[0]["purpose"] == "Board call"


def test_new_times_avoid_the_days_off(monkeypatch):
    """Re-offering Thursday to somebody whose Thursday you just cancelled."""
    seen = {}

    class Avail(_Avail):
        def open_slots(self, company_id, **kw):
            seen.update(kw)
            return super().open_slots(company_id, **kw)

    svc, _, _, _ = _svc(monkeypatch, [_row(THU, "Board call", attendees=["a@x.com"])],
                        avail=Avail())
    svc.apply("co1", DAYS)

    assert seen["earliest"] == "2026-08-22"      # the day after the last day off


def test_a_cancellation_google_refused_leaves_the_meeting_alone(monkeypatch):
    """A row deleted here while Google still holds it is a meeting nothing shows."""
    svc, reqs, deleted, _ = _svc(
        monkeypatch, [_row(THU, "Board call", attendees=["a@x.com"])], cancel_ok=False)
    out = svc.apply("co1", DAYS)

    assert out["failed"] == ["Board call"]
    assert deleted == [] and reqs.opened == []


def test_cancelled_but_not_re_offered_is_reported_as_cleared(monkeypatch):
    """They know it is off and have been offered nothing. That is not 'rescheduled'."""
    svc, _, _, _ = _svc(monkeypatch, [_row(THU, "Board call", attendees=["a@x.com"])],
                        avail=_Avail(error={"error": "all busy", "code": "ALL_BUSY"}))
    out = svc.apply("co1", DAYS)

    assert out["cleared"] == ["Board call"] and out["reoffered"] == []


def test_somebody_already_mid_negotiation_is_not_sent_a_second_offer(monkeypatch):
    svc, reqs, _, _ = _svc(monkeypatch,
                           [_row(THU, "Board call", attendees=["a@x.com"])],
                           requests=_Requests(existing=["a@x.com"]))
    out = svc.apply("co1", DAYS)

    assert reqs.opened == []
    assert out["cleared"] == ["Board call"]


def test_one_failure_does_not_stop_the_rest(monkeypatch):
    rows = [_row(THU, "Board call", attendees=["a@x.com"], ext="gA"),
            _row(FRI, "Focus time", ext="gB")]
    svc, _, _, _ = _svc(monkeypatch, rows)

    def half(self, company_id, item, *, notify):
        return item["title"] != "Board call"

    monkeypatch.setattr(UnavailabilityService, "_cancel", half)
    out = svc.apply("co1", DAYS)

    assert out["failed"] == ["Board call"]
    assert out["cleared"] == ["Focus time"]


# ── The tool refuses to act on one call ──────────────────────────────────────

def _agent(monkeypatch, planned=None, applied=None):
    import app.services.scheduling.unavailability_service as mod

    calls = []

    class Svc:
        def plan(self, company_id, days, **kw):
            calls.append(("plan", days))
            return planned or {"days": days, "affected": [], "count": 0}

        def apply(self, company_id, days, **kw):
            calls.append(("apply", days))
            return applied or {"days": days, "cleared": [], "reoffered": [], "failed": []}

    monkeypatch.setattr(mod, "UnavailabilityService", Svc)
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co1"
    return agent, calls


def test_without_confirm_it_only_plans(monkeypatch):
    """'I'm out Thursday' is not consent to whatever happens to be in the diary."""
    agent, calls = _agent(monkeypatch, planned={
        "days": DAYS, "count": 2, "affected": [
            {"title": "Board call", "attendees": ["a@x.com"], "action": "reschedule"},
            {"title": "Focus", "attendees": [], "action": "clear"}]})
    out, action = agent._set_unavailable({"days": DAYS})

    assert [c[0] for c in calls] == ["plan"]
    assert out["confirmed"] is False
    assert out["people"] == ["a@x.com"]
    assert "NOTHING HAS HAPPENED YET" in out["instruction"]
    assert action["type"] == "unavailability_plan"


def test_confirm_is_what_makes_it_act(monkeypatch):
    agent, calls = _agent(monkeypatch, applied={
        "days": DAYS, "cleared": ["Focus"], "reoffered": ["Board call"], "failed": []})
    out, action = agent._set_unavailable({"days": DAYS, "confirm": True})

    assert [c[0] for c in calls] == ["apply"]
    assert out["confirmed"] is True
    assert action["type"] == "unavailability_applied"


def test_a_weekday_name_is_refused(monkeypatch):
    agent, calls = _agent(monkeypatch)
    out, _ = agent._set_unavailable({"days": []})

    assert "won't guess" in out["error"]
    assert calls == []


def test_nothing_booked_says_so_rather_than_asking_to_confirm(monkeypatch):
    agent, _ = _agent(monkeypatch)
    out, _ = agent._set_unavailable({"days": DAYS})

    assert "Nothing is booked" in out["instruction"]
    assert "do not call this again" in out["instruction"]


# ── What it calls the meeting when it writes again ───────────────────────────
#
# Caught live: the re-offer went out with the subject "Coffee - ritu?" - to Ritu. Two
# faults at once. The diary title carries the contact's name appended for the founder's
# benefit, and re-offering off the title sent that name back to the person it belongs to;
# then `.capitalize()` lowercased the rest of it.

def test_the_re_offer_uses_the_purpose_not_the_diary_title(monkeypatch):
    row = _row(THU, "Coffee - Ritu", attendees=["a@x.com"])
    row["metadata"]["purpose"] = "coffee"
    svc, reqs, _, _ = _svc(monkeypatch, [row])
    svc.apply("co1", DAYS)

    assert reqs.opened[0]["purpose"] == "coffee"


def test_an_older_row_without_a_purpose_still_re_offers(monkeypatch):
    """Rows written before the purpose was kept fall back to the title."""
    svc, reqs, _, _ = _svc(monkeypatch,
                           [_row(THU, "Board call", attendees=["a@x.com"])])
    svc.apply("co1", DAYS)

    assert reqs.opened[0]["purpose"] == "Board call"


def test_a_subject_does_not_lowercase_the_rest_of_itself():
    subject, _ = CeoAgent._meeting_invite_text(
        "Ritu", "Coffee with Ritu", [THU.isoformat()], "Asia/Kolkata", 30)

    assert subject == "Coffee with Ritu?"


def test_a_lowercase_purpose_still_starts_with_a_capital():
    subject, _ = CeoAgent._meeting_invite_text(
        None, "a quick catch-up", [THU.isoformat()], "Asia/Kolkata", 30)

    assert subject == "A quick catch-up?"


# ── The sentence that makes it a message from a person ───────────────────────
#
# Caught live, from the other side: Ritu got Google's cold cancellation and then an email
# asking about times, with nothing connecting the two and nobody saying sorry. Nobody
# arranging this by hand would send that.

def test_a_cancellation_re_offer_says_why(monkeypatch):
    svc, reqs, _, _ = _svc(monkeypatch,
                           [_row(THU, "Board call", attendees=["a@x.com"])])
    svc.apply("co1", DAYS)

    note = reqs.opened[0]["opening_note"]
    assert "had to cancel" in note and "Sorry" in note


def test_the_founders_reason_is_used_when_they_gave_one(monkeypatch):
    svc, reqs, _, _ = _svc(monkeypatch,
                           [_row(THU, "Board call", attendees=["a@x.com"])])
    svc.apply("co1", DAYS, reason="I'm travelling")

    assert "I'm travelling" in reqs.opened[0]["opening_note"]


def test_no_reason_stays_vague_rather_than_inventing_one(monkeypatch):
    """Inventing a reason for somebody's absence is not ours to do."""
    svc, reqs, _, _ = _svc(monkeypatch,
                           [_row(THU, "Board call", attendees=["a@x.com"])])
    svc.apply("co1", DAYS)

    assert "something has come up" in reqs.opened[0]["opening_note"]


def test_the_note_leads_the_email_and_changes_the_ask():
    _, body = CeoAgent._meeting_invite_text(
        "Ritu", "coffee", [THU.isoformat()], "Asia/Kolkata", 30,
        "I've had to cancel our Thursday - something has come up. Sorry about that.")

    assert body.index("had to cancel") < body.index("Would any of these")
    # "would any of these work for coffee" reads as though nothing happened.
    assert "work instead?" in body


def test_a_first_ask_carries_no_apology():
    _, body = CeoAgent._meeting_invite_text(
        "Ritu", "coffee", [THU.isoformat()], "Asia/Kolkata", 30)

    assert "instead" not in body
    assert "work for coffee" in body


# ── The third place a cancellation has to reach ──────────────────────────────
#
# Caught from a real briefing the morning after. The meeting was correctly removed from
# Google and from the diary, and the `scheduling_requests` row was left saying `booked` at
# 3:30 - so the next day's brief told the founder to confirm a coffee that had been
# cancelled the day before. Two places cleaned out of three reads exactly like none.

def test_cancelling_closes_the_conversation_that_booked_it(monkeypatch):
    import app.repositories.scheduling_request_repository as req_mod

    patched = []

    class Repo:
        def patch(self, rid, data):
            patched.append((rid, data))
            return {"id": rid}

    monkeypatch.setattr(req_mod, "SchedulingRequestRepository", lambda: Repo())
    UnavailabilityService._close_booking("co1", {
        "metadata": {"scheduling_request_id": "sr7"}})

    (rid, data), = patched
    assert rid == "sr7"
    assert data["status"] == "handed_back"
    assert data["chosen_slot"] is None
    assert "cancelled" in data["handed_back_why"]


def test_a_meeting_nobody_arranged_has_no_row_to_close(monkeypatch):
    import app.repositories.scheduling_request_repository as req_mod

    class Repo:
        def patch(self, rid, data):
            raise AssertionError("nothing to close")

    monkeypatch.setattr(req_mod, "SchedulingRequestRepository", lambda: Repo())
    UnavailabilityService._close_booking("co1", {"metadata": {}})
    UnavailabilityService._close_booking("co1", {})


def test_the_cancel_path_closes_it(monkeypatch):
    """Wired, not just available - the bug was that the link existed and nothing followed
    it."""
    import inspect

    src = inspect.getsource(UnavailabilityService._cancel)
    assert "_close_booking" in src

    from app.services.scheduling.declined_invite_service import DeclinedInviteService

    assert "_close_booking" in inspect.getsource(DeclinedInviteService._cancel)
