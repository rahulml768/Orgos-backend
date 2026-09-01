"""Offering interview times, and letting the candidate pick.

Arranging an interview was the one step that happened entirely outside the product - in an
inbox, over days, invisible to everything here. A stage sat at `screened` for a week and
nothing showed why, because the reason was "still trying to find a time" and that was not
a state anything could see.
"""

from datetime import datetime, timedelta, timezone

from app.services.hiring.interview_invite_service import InterviewInviteService


def _at(hours):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def _svc(candidate=None, invites=None, busy=None):
    svc = InterviewInviteService.__new__(InterviewInviteService)
    store = list(invites or [])
    cand = candidate or {"id": "c1", "company_id": "co1", "kind": "human",
                         "name": "Priya", "requisition_id": "r1"}
    booked = []

    class Invites:
        def create(self, data):
            row = {"id": f"i{len(store) + 1}", "chosen_at": None, **data}
            store.append(row)
            return row

        def by_token(self, token):
            return next((i for i in store if i.get("token") == token), None)

        def open_for(self, cid):
            return next((i for i in store
                         if i["candidate_id"] == cid and not i.get("chosen_at")), None)

        def patch(self, iid, data):
            row = next(i for i in store if i["id"] == iid)
            row.update(data)
            return row

    class Cands:
        def get_by_id(self, cid):
            return dict(cand) if cid == cand["id"] else None

    svc._invites = Invites()
    svc._cands = Cands()
    svc._filter_busy = lambda company_id, times, duration: (
        [t for t in times if t.isoformat() not in (busy or [])],
        [t for t in times if t.isoformat() in (busy or [])], True)
    # (calendar_item_id, google) - the Google half is empty here; the workspaces in these
    # tests have no calendar connected, which is the case that must keep working.
    svc._book = lambda invite, chosen: (booked.append(chosen) or "cal1", {})
    return svc, store, booked


# ── Offering ─────────────────────────────────────────────────────────────────

def test_times_already_past_are_not_offered():
    svc, _, _ = _svc()
    out = svc.offer("co1", "c1", times=[_at(-5), _at(-1)])
    assert "error" in out and "future" in out["error"]


def test_a_clash_with_something_already_booked_is_dropped_and_named():
    clash = _at(24)
    svc, _, _ = _svc(busy=[clash])
    out = svc.offer("co1", "c1", times=[clash, _at(48)])

    assert out["offered"] == 1
    assert out["dropped_as_busy"] == [clash]


def test_what_the_check_cannot_see_is_said_out_loud():
    """A clean-looking diary we cannot actually see is how a double booking goes out with
    our name on it."""
    svc, _, _ = _svc()
    out = svc.offer("co1", "c1", times=[_at(24)])

    assert "personal calendar" in out["calendar_note"]


def test_only_a_person_is_offered_a_time():
    svc, _, _ = _svc(candidate={"id": "c1", "company_id": "co1", "kind": "native_agent"})
    assert "error" in svc.offer("co1", "c1", times=[_at(24)])


def test_a_second_offer_closes_the_first():
    """Two live links in one inbox means whichever they click is a coin toss the company
    then has to honour."""
    svc, store, _ = _svc()
    svc.offer("co1", "c1", times=[_at(24)])
    svc.offer("co1", "c1", times=[_at(48)])

    live = [i for i in store if not i.get("chosen_at")
            and i.get("expires_at", "") > datetime.now(timezone.utc).isoformat()]
    assert len(live) == 1


def test_the_token_is_not_guessable():
    svc, store, _ = _svc()
    svc.offer("co1", "c1", times=[_at(24)])
    assert len(store[0]["token"]) >= 20


# ── Choosing ─────────────────────────────────────────────────────────────────

def test_the_candidate_picks_and_it_is_booked():
    svc, store, booked = _svc()
    slot = _at(24)
    svc.offer("co1", "c1", times=[slot, _at(48)])
    token = store[0]["token"]

    out = svc.choose(token, store[0]["options"][0])

    assert out["status"] == "booked"
    assert len(booked) == 1


def test_a_time_typed_into_the_url_is_refused():
    """A meeting nobody agreed to is one nobody will be at."""
    svc, store, booked = _svc()
    svc.offer("co1", "c1", times=[_at(24)])
    out = svc.choose(store[0]["token"], _at(200))

    assert "error" in out and "not one of the options" in out["error"]
    assert booked == []


def test_clicking_twice_shows_the_booking_rather_than_an_error():
    """A link opened on two devices is not a mistake to punish."""
    svc, store, booked = _svc()
    svc.offer("co1", "c1", times=[_at(24)])
    token, first = store[0]["token"], store[0]["options"][0]

    svc.choose(token, first)
    again = svc.choose(token, first)

    assert again["status"] == "booked" and again["already"] is True
    assert len(booked) == 1


def test_an_expired_invitation_cannot_be_accepted():
    """Otherwise it is accepted in March for a role filled in January."""
    svc, store, _ = _svc()
    svc.offer("co1", "c1", times=[_at(24)])
    store[0]["expires_at"] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()

    out = svc.choose(store[0]["token"], store[0]["options"][0])
    assert "error" in out and "expired" in out["error"]


def test_an_unknown_token_says_nothing_about_anyone():
    svc, _, _ = _svc()
    assert svc.view("nope") == {"error": "not found"}


def test_the_view_never_leaks_more_than_this_one_invitation():
    svc, store, _ = _svc()
    svc.offer("co1", "c1", times=[_at(24)], note="45 minutes with the team")
    shown = svc.view(store[0]["token"])

    assert set(shown) == {"status", "options", "duration_minutes", "note"}
    assert shown["status"] == "open"


def test_a_calendar_that_refuses_does_not_tell_the_candidate_it_failed():
    """The booking is theirs; a calendar that would not take it is our problem."""
    svc, store, _ = _svc()
    svc._book = lambda invite, chosen: (None, {})
    svc.offer("co1", "c1", times=[_at(24)])

    out = svc.choose(store[0]["token"], store[0]["options"][0])
    assert out["status"] == "booked"
    # And no joining address is claimed when no meeting could be created.
    assert out["join_url"] is None
    assert out["invited_by_google"] is False
