"""Reading the answer to a question we asked.

The half of scheduling that decides whether any of it was worth building: an offer nobody
reads the reply to is a form, not an assistant.

What these guard is mostly the REFUSING, because every verdict except `unclear` reaches
somebody's diary. Two bounds carry the whole design:

  * a reply can only ever book a time from `options` - one this product put in front of
    that person - so a misread picks the wrong row, never invents a meeting;
  * no date the MODEL produced reaches an email or a calendar at all. It reads sentences;
    `propose_slots` does the arithmetic.
"""

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.services.scheduling.scheduling_reply_service import _SYSTEM, SchedulingReplyService
from app.repositories.scheduling_request_repository import SchedulingRequestRepository

IST = ZoneInfo('Asia/Kolkata')
# Always exercise future scheduling. A fixed date silently turns these into past-time
# tests once the wall clock reaches it.
BASE = (datetime.now(timezone.utc) + timedelta(days=7)).replace(
    hour=10, minute=0, second=0, microsecond=0)
OPTIONS = [BASE, BASE + timedelta(days=1), BASE + timedelta(days=2)]


class _Requests:
    def __init__(self):
        self.calls = []

    def book(self, rid, **kw):
        self.calls.append(("book", rid, kw))
        return {"id": rid}

    def hand_back(self, rid, why):
        self.calls.append(("hand_back", rid, why))
        return {"id": rid}

    def close(self, rid, status):
        self.calls.append(("close", rid, status))
        return {"id": rid}

    def next_round(self, rid, *, options, round_no):
        self.calls.append(("next_round", rid, {"options": options, "round": round_no}))
        return {"id": rid}

    def patch(self, rid, data):
        self.calls.append(("patch", rid, data))
        return {"id": rid}

    def mark_sent(self, rid, **kw):
        self.calls.append(("mark_sent", rid, kw))
        return {"id": rid}

    def pending_send(self, limit=25):
        return list(self.unsent)

    unsent = ()

    def did(self, name):
        return [c for c in self.calls if c[0] == name]


class _Avail:
    def __init__(self, busy=None, slots=None, error=None):
        self._busy = {str(b) for b in (busy or [])}
        self._slots, self._error = slots, error

    def filter_busy(self, company_id, times, duration):
        free = [t for t in times if t.isoformat() not in self._busy]
        taken = [t for t in times if t.isoformat() in self._busy]
        return free, taken, False

    def open_slots(self, company_id, **kw):
        if self._error:
            return self._error
        return {"slots": [t.isoformat() for t in (self._slots or OPTIONS)],
                "timezone": "Asia/Kolkata", "calendar_checked": True}


def _req(**over):
    return {"id": "sr1", "company_id": "co1", "contact_email": "sarah@acme.com",
            "contact_name": "Sarah", "purpose": "coffee", "duration_minutes": 30,
            "options": [o.isoformat() for o in OPTIONS], "timezone": "Asia/Kolkata",
            "round": 1, **over}


def _svc(monkeypatch, verdict, *, avail=None, calendar=None):
    """The service with the model's answer fixed and the outside world stubbed."""
    import app.services.scheduling.calendar_service as cal_mod
    import app.services.scheduling.google_calendar_sync_service as sync_mod

    reqs = _Requests()
    svc = SchedulingReplyService(requests=reqs, avail=avail or _Avail())
    svc._judge = lambda req, message, options: verdict
    svc.emails = []
    svc._send_email = lambda req, subject, body: (
        svc.emails.append({"to": req["contact_email"], "subject": subject, "body": body})
        or {"type": "tool_action_sent"})
    told = []
    svc._tell_founder = lambda req, line: told.append(line)

    class Sync:
        async def create_meeting(self, *a, **kw):
            return calendar if calendar is not None else {"id": "gcal1",
                                                          "htmlLink": "http://x",
                                                          "hangoutLink": "http://meet"}

    class Cal:
        def create_item(self, company_id, data):
            return {"id": "item1"}

    monkeypatch.setattr(sync_mod, "GoogleCalendarSyncService", Sync)
    monkeypatch.setattr(cal_mod, "CalendarService", Cal)
    return svc, reqs, told


MSG = {"raw": {"TextBody": "whatever"}}


def test_a_new_contact_reply_can_claim_a_founder_held_request():
    seen = {}

    class Query:
        def update(self, value):
            seen["update"] = value
            return self

        def eq(self, field, value):
            seen[field] = value
            return self

        def in_(self, field, values):
            seen[field] = tuple(values)
            return self

        def execute(self):
            return type("Result", (), {"data": [{"id": "sr1"}]})()

    class DB:
        def table(self, name):
            seen["table"] = name
            return Query()

    repo = SchedulingRequestRepository.__new__(SchedulingRequestRepository)
    repo._db, repo._table = DB(), "scheduling_requests"

    assert repo.claim("sr1") is True
    assert seen["status"] == ("offered", "needs_founder")


# ── They picked one ──────────────────────────────────────────────────────────

def test_picking_an_offered_time_books_it(monkeypatch):
    svc, reqs, told = _svc(monkeypatch, {"verdict": "picked", "index": 1})
    assert svc.handle(_req(), MSG) == "booked"

    (_, _, kw), = reqs.did("book")
    assert kw["chosen_slot"] == OPTIONS[1].isoformat()
    assert kw["external_event_id"] == "gcal1"
    assert "picked" in told[0] and "Sarah" in told[0]


def test_an_index_outside_the_offered_list_books_nothing(monkeypatch):
    """'Probably the first one' is a meeting nobody agreed to."""
    svc, reqs, told = _svc(monkeypatch, {"verdict": "picked", "index": 9})
    assert svc.handle(_req(), MSG) == "handed_back"

    assert reqs.did("book") == []
    assert "could not identify" in reqs.did("hand_back")[0][2]


def test_a_picked_index_that_is_not_a_number_books_nothing(monkeypatch):
    svc, reqs, _ = _svc(monkeypatch, {"verdict": "picked", "index": None})
    assert svc.handle(_req(), MSG) == "handed_back"
    assert reqs.did("book") == []


def test_a_slot_taken_since_we_offered_it_is_not_booked_over(monkeypatch):
    """Days pass between offering and answering, and the diary moves."""
    svc, reqs, told = _svc(monkeypatch, {"verdict": "picked", "index": 0},
                           avail=_Avail(busy=[OPTIONS[0].isoformat()]))
    assert svc.handle(_req(), MSG) == "handed_back"

    assert reqs.did("book") == []
    assert "They have NOT been told" in told[0]   # the founder must close the loop


def test_a_calendar_that_refused_is_said_plainly(monkeypatch):
    """They think they have a meeting. If no invitation went, that must be said."""
    svc, reqs, told = _svc(monkeypatch, {"verdict": "picked", "index": 0}, calendar={})
    assert svc.handle(_req(), MSG) == "booked"

    assert "NOT in your Google" in told[0]
    assert reqs.did("book")[0][2]["external_event_id"] is None


# ── They said no ─────────────────────────────────────────────────────────────

def test_declining_asks_once_for_a_workable_time(monkeypatch):
    svc, reqs, told = _svc(monkeypatch, {"verdict": "declined", "note": "too busy"})
    assert svc.handle(_req(), MSG) == "declined"

    assert reqs.did("close") == []
    assert reqs.did("patch")[0][2]["round"] == 2
    assert len(svc.emails) == 1
    assert "asked what would suit" in told[0] and "too busy" in told[0]


def test_a_hard_decline_closes_without_sending_again(monkeypatch):
    svc, reqs, told = _svc(
        monkeypatch,
        {"verdict": "declined", "note": "does not want to connect"},
    )
    message = {"raw": {"TextBody": "Thanks, but I don't want to connect."}}

    assert svc.handle(_req(), message) == "declined"
    assert reqs.did("close")[0][2] == "declined"
    assert reqs.did("patch") == []
    assert svc.emails == []
    assert "did not send anything else" in told[0]


def test_busy_is_not_mistaken_for_a_hard_decline():
    assert SchedulingReplyService._is_hard_decline(
        {"raw": {"TextBody": "I am busy this week, can we find another time?"}}
    ) is False


def test_only_the_new_reply_is_judged_not_the_quoted_thread():
    message = {"raw": {"TextBody": (
        "Friday at 3 PM works for me.\r\n\r\n"
        "On Wed, 9 Sep 2026 at 21:17, Alex <alex@example.com>\r\n"
        "wrote:\r\n> Earlier someone wrote: I don't want to connect."
    )}}

    assert SchedulingReplyService._latest_reply_text(message) == (
        "Friday at 3 PM works for me."
    )
    assert SchedulingReplyService._is_hard_decline(message) is False


def test_a_handled_scheduling_reply_leaves_the_generic_inbox_lane(monkeypatch):
    """One inbound turn must never get both a scheduling reply and a generic draft."""
    seen = {}

    class Query:
        def update(self, value):
            seen["update"] = value
            return self

        def eq(self, field, value):
            seen[field] = value
            return self

        def execute(self):
            return type("Result", (), {"data": [{"id": "email-1"}]})()

    class DB:
        def table(self, name):
            seen["table"] = name
            return Query()

    monkeypatch.setattr(
        "app.services.scheduling.scheduling_reply_service.supabase", DB())
    SchedulingReplyService._consume_message(
        _req(), {"id": "email-1"}, "declined")

    assert seen["table"] == "inbound_emails"
    assert seen["id"] == "email-1"
    assert seen["update"]["attention"] == "hold"
    assert seen["update"]["attention_by"] == "scheduling"
    assert seen["update"]["draft_status"] == "skipped"


def test_scheduling_owns_its_reply_before_the_generic_drafter_runs():
    src = open("app/main.py", encoding="utf-8").read()
    scheduling = src.index(
        'sched = await _step("scheduling replies", scheduling_replies, "sweep")')
    generic = src.index(
        'drafted = await _step("inbound reply", inbound_reply, "sweep"')
    assert scheduling < generic


# ── They proposed their own time ─────────────────────────────────────────────

def test_a_counter_proposal_is_never_booked(monkeypatch):
    svc, reqs, told = _svc(monkeypatch, {"verdict": "countered",
                                         "counter": "Friday at 4pm"})
    assert svc.handle(_req(), MSG) == "reoffered"

    assert reqs.did("book") == []
    assert reqs.did("next_round")[0][2]["round"] == 2


def test_what_goes_out_is_generated_not_read_off_their_reply(monkeypatch):
    """The whole point of the redesign: the model never produces a date.

    Measured twice on one sentence - "can we do Friday at 4pm instead?" - the model
    answered 2024-08-21 (a Wednesday two years back) before the year was in the prompt,
    and 2026-08-23 (a Sunday) after. Nothing validates its way out of the second one: it
    is future, in-horizon and a plausible business day, and simply not the day they asked
    for. So no answer of the model's reaches the offered list at all.
    """
    svc, reqs, told = _svc(monkeypatch, {"verdict": "countered",
                                         "counter": "2026-08-23T16:00:00+05:30"})
    svc.handle(_req(), MSG)

    (_, _, kw), = reqs.did("next_round")
    assert kw["options"] == [o.isoformat() for o in OPTIONS]   # from the working week
    assert "2026-08-23" not in str(kw["options"])


def test_the_founder_is_told_what_they_actually_asked_for(monkeypatch):
    """Unresolved and in their words, next to times that are arithmetic."""
    svc, reqs, told = _svc(monkeypatch, {"verdict": "countered",
                                         "counter": "Friday afternoon would be better"})
    svc.handle(_req(), MSG)

    assert "Friday afternoon would be better" in told[0]
    assert "I'm offering" in told[0]


def test_their_wording_falls_back_to_the_note(monkeypatch):
    svc, reqs, told = _svc(monkeypatch, {"verdict": "countered", "counter": None,
                                         "note": "wants it later in the week"})
    svc.handle(_req(), MSG)

    assert "wants it later in the week" in told[0]


def test_the_round_cap_hands_it_to_a_person(monkeypatch):
    """A fourth ask is not persistence, it is a bot nobody can turn off."""
    from app.repositories.scheduling_request_repository import MAX_ROUNDS

    svc, reqs, told = _svc(monkeypatch, {"verdict": "countered", "counter": "friday",
                                         "note": "friday would be better"})
    assert svc.handle(_req(round=MAX_ROUNDS), MSG) == "handed_back"

    assert reqs.did("next_round") == []
    assert f"round {MAX_ROUNDS} times" in told[0]


def test_nothing_left_to_offer_hands_back(monkeypatch):
    svc, reqs, _ = _svc(monkeypatch, {"verdict": "countered", "counter": "sometime"},
                        avail=_Avail(error={"error": "every workable time is booked",
                                            "code": "ALL_BUSY"}))
    assert svc.handle(_req(), MSG) == "handed_back"
    assert reqs.did("next_round") == []


# ── Everything else ──────────────────────────────────────────────────────────

def test_unclear_goes_to_a_person_and_touches_nothing(monkeypatch):
    svc, reqs, told = _svc(monkeypatch, {"verdict": "unclear",
                                         "note": "asked who else is coming"})
    assert svc.handle(_req(), MSG) == "handed_back"

    assert reqs.did("book") == [] and reqs.did("next_round") == []
    assert "asked who else is coming" in told[0]


def test_a_model_that_did_not_answer_changes_nothing(monkeypatch):
    """Try again next tick. A missing verdict is not a verdict."""
    svc, reqs, told = _svc(monkeypatch, None)
    assert svc.handle(_req(), MSG) == "unread"

    assert reqs.calls == [] and told == []


def test_a_request_with_unreadable_options_is_handed_back(monkeypatch):
    svc, reqs, _ = _svc(monkeypatch, {"verdict": "picked", "index": 0})
    assert svc.handle(_req(options=["not a time"]), MSG) == "handed_back"
    assert reqs.did("book") == []


def test_an_unrecognised_verdict_is_treated_as_unclear():
    """The model returning something unexpected must never touch a diary."""
    svc = SchedulingReplyService(requests=_Requests(), avail=_Avail())

    class Resp:
        class choices0:
            class message:
                content = '{"verdict": "book_it_now", "index": 0}'
        choices = [choices0]

    import app.agents.ceo.agent as ceo

    original = ceo._llm_call
    ceo._llm_call = lambda *a, **k: Resp
    try:
        out = svc._judge(_req(), MSG, OPTIONS)
    finally:
        ceo._llm_call = original

    assert out["verdict"] == "unclear"


# ── Times the model made up ──────────────────────────────────────────────────
#
# Measured, not hypothetical: asked to resolve "Friday at 4pm" with no year in the
# reference date, the model returned 2024-08-21 on three attempts out of three - a real
# Wednesday two years in the past. It parses and it looks deliberate. Nothing downstream
# can tell, because a past date has nothing booked against it: the busy check calls it
# free and it goes back to the contact as an option.




def test_the_reference_date_given_to_the_model_carries_the_year(monkeypatch):
    """The cause, not just the symptom: with no year there is nothing to anchor to."""
    captured = {}

    class Resp:
        class c0:
            class message:
                content = '{"verdict": "unclear", "note": "x"}'
        choices = [c0]

    import app.agents.ceo.agent as ceo

    original = ceo._llm_call

    def spy(*a, **k):
        captured["prompt"] = k["messages"][1]["content"]
        return Resp

    ceo._llm_call = spy
    try:
        SchedulingReplyService(requests=_Requests(), avail=_Avail())._judge(
            _req(), MSG, OPTIONS)
    finally:
        ceo._llm_call = original

    assert str(datetime.now(timezone.utc).year) in captured["prompt"]
    assert "DO NOT RETURN A DATE" in _SYSTEM


# ── Sending the rounds after the first ───────────────────────────────────────
#
# The hole this closes: `next_round` wrote new times and set the row to `pending_send`,
# the founder was told three more were "ready to go out", and NOTHING anywhere read that
# status. The conversation dead-ended one round in while the founder believed it had not.

def _sender(monkeypatch, *, autosend, outcome):
    from app.agents.ceo.agent import CeoAgent
    import app.repositories.integration_repository as int_mod

    reqs = _Requests()
    svc = SchedulingReplyService(requests=reqs, avail=_Avail())
    told = []
    svc._tell_founder = lambda req, line: told.append(line)

    monkeypatch.setattr(int_mod, "IntegrationRepository", lambda: object())
    monkeypatch.setattr(CeoAgent, "_scheduling_sender",
                        lambda self: {"account_ref": "me@gmail.com",
                                      "address": "me@gmail.com", "autosend": autosend})
    monkeypatch.setattr(CeoAgent, "_auto_send_result",
                        lambda self, *a, **k: ({}, outcome))
    monkeypatch.setattr(CeoAgent, "_prepare_tool_action",
                        lambda self, a: ({}, outcome))
    return svc, reqs, told


def test_a_written_offer_actually_goes_out(monkeypatch):
    svc, reqs, _ = _sender(monkeypatch, autosend=True,
                           outcome={"type": "tool_action_sent"})

    assert svc._send_offer(_req()) is True
    assert reqs.did("mark_sent")[0][1] == "sr1"


def test_an_offer_waiting_on_approval_stays_unsent(monkeypatch):
    """Correct, not broken - and it must not be recorded as offered.

    The shape changed: this used to be a `tool_action_draft`, which only the chat stream
    renders, so from a sweep it was a card nobody ever saw. It is an approvals row now.
    """
    svc, raised = _gate_off(monkeypatch)
    svc._requests = _Requests()

    assert svc._send_offer(_req()) is False
    assert svc._requests.did("mark_sent") == []
    assert svc._requests.did("hand_back") == []      # still live, waiting on the founder
    assert raised[0]["type"] == "scheduling_offer"


def test_a_follow_up_that_could_not_send_is_handed_back(monkeypatch):
    svc, reqs, told = _sender(monkeypatch, autosend=True,
                              outcome={"type": "error", "message": "gmail is down"})

    assert svc._send_offer(_req()) is False
    assert "could not be sent" in reqs.did("hand_back")[0][2]
    assert "gmail is down" in told[0]


def test_the_founder_is_told_which_of_the_two_is_happening(monkeypatch):
    """"Ready to go out" when it is queued behind an approval reads as done."""
    svc, reqs, told = _svc(monkeypatch, {"verdict": "countered", "counter": "3pm"})
    svc._can_autosend = lambda company_id: True
    svc.handle(_req(), MSG)
    assert "going out now" in told[0]

    svc2, _, told2 = _svc(monkeypatch, {"verdict": "countered", "counter": "3pm"})
    svc2._can_autosend = lambda company_id: False
    svc2.handle(_req(), MSG)
    assert "waiting on your approval" in told2[0]


# ── Answering the time they actually asked for ───────────────────────────────
#
# "3pm" carries one piece of information nothing else has: the hour they want. Replying
# with three times of our own instead reads as not listening - we can see whether 3pm is
# free, and a person with the same calendar would say so.
#
# What makes it safe is the split: the DATE comes from the list we sent (ours), the CLOCK
# TIME from their words (theirs). The model only points at which offered day they mean -
# an index into three items, which is checkable, unlike a date.

def _counter_verdict(**kw):
    return {"verdict": "countered", "counter": "3pm", **kw}


def test_a_time_they_asked_for_that_is_free_is_taken(monkeypatch):
    """They proposed it. Agreeing to somebody's own proposal invents nothing."""
    svc, reqs, told = _svc(monkeypatch, _counter_verdict(counter_time="15:00",
                                                         counter_day=0))
    assert svc.handle(_req(), MSG) == "booked"

    (_, _, kw), = reqs.did("book")
    booked = datetime.fromisoformat(kw["chosen_slot"])
    assert booked.astimezone(IST).date() == OPTIONS[0].astimezone(IST).date()
    assert "you were free, so I took it" in told[0]


def test_the_date_comes_from_our_list_not_from_the_model(monkeypatch):
    """counter_day is a pointer into the offer, so only the hour is theirs."""
    svc, reqs, _ = _svc(monkeypatch, _counter_verdict(counter_time="15:00",
                                                      counter_day=2))
    svc.handle(_req(), MSG)

    booked = datetime.fromisoformat(reqs.did("book")[0][2]["chosen_slot"])
    assert booked.astimezone(IST).date() == OPTIONS[2].astimezone(IST).date()


def test_one_offered_day_needs_no_pointer(monkeypatch):
    """The 'is tomorrow free?' case - every option on one day, nothing to point at."""
    same_day = [BASE, BASE.replace(hour=11), BASE.replace(hour=12)]
    svc, reqs, _ = _svc(monkeypatch, _counter_verdict(counter_time="15:00"))
    assert svc.handle(_req(options=[o.isoformat() for o in same_day]), MSG) == "booked"

    booked = datetime.fromisoformat(reqs.did("book")[0][2]["chosen_slot"])
    assert booked.astimezone(IST).date() == BASE.astimezone(IST).date()


def test_an_ambiguous_day_is_not_guessed_at(monkeypatch):
    """Three days offered, no pointer - which 3pm? Fresh times instead."""
    svc, reqs, _ = _svc(monkeypatch, _counter_verdict(counter_time="15:00",
                                                      counter_day=None))
    assert svc.handle(_req(), MSG) == "reoffered"
    assert reqs.did("book") == []


def test_a_time_they_asked_for_that_is_busy_offers_the_next_ones(monkeypatch):
    """Searched forward FROM their time - they said roughly when suits."""
    taken = datetime.combine(OPTIONS[0].astimezone(IST).date(), time(15, 0), tzinfo=IST)
    later = [BASE + timedelta(hours=8), BASE + timedelta(hours=9)]
    svc, reqs, told = _svc(monkeypatch,
                           _counter_verdict(counter_time="15:00", counter_day=0),
                           avail=_Avail(busy=[taken.isoformat()], slots=later))
    assert svc.handle(_req(), MSG) == "reoffered"

    assert reqs.did("book") == []
    assert "you're busy then" in told[0]
    assert "next free ones" in told[0]


def test_an_hour_that_has_already_passed_is_not_a_time(monkeypatch):
    """'3pm' answered at 5pm. Not their mistake, just not a time."""
    past = [datetime.now(timezone.utc) - timedelta(days=1)]
    svc, reqs, _ = _svc(monkeypatch, _counter_verdict(counter_time="15:00",
                                                      counter_day=0))
    assert svc.handle(_req(options=[p.isoformat() for p in past]), MSG) == "reoffered"
    assert reqs.did("book") == []


def test_an_unparseable_clock_time_falls_back(monkeypatch):
    svc, reqs, _ = _svc(monkeypatch, _counter_verdict(counter_time="afternoon",
                                                      counter_day=0))
    assert svc.handle(_req(), MSG) == "reoffered"
    assert reqs.did("book") == []


def test_no_clock_time_at_all_falls_back(monkeypatch):
    """'Not that week' names no hour - nothing to check."""
    svc, reqs, _ = _svc(monkeypatch, _counter_verdict(counter_time=None))
    assert svc.handle(_req(), MSG) == "reoffered"
    assert reqs.did("book") == []


def test_a_day_pointer_outside_the_list_is_ignored(monkeypatch):
    svc, reqs, _ = _svc(monkeypatch, _counter_verdict(counter_time="15:00",
                                                      counter_day=9))
    assert svc.handle(_req(), MSG) == "reoffered"
    assert reqs.did("book") == []


# ── What actually reaches the other person ───────────────────────────────────
#
# Google's invitation goes out on booking (sendUpdates=all) and for somebody who picked a
# time off a list that is arguably enough. It is not enough for somebody who ASKED - "can
# we do 3pm instead?" answered by a silent calendar entry is a machine replying, and they
# are left to infer that the answer was yes.

def test_a_booking_is_confirmed_in_words_not_only_by_an_invite(monkeypatch):
    svc, reqs, told = _svc(monkeypatch, {"verdict": "picked", "index": 1})
    svc.handle(_req(), MSG)

    assert len(svc.emails) == 1
    assert svc.emails[0]["to"] == "sarah@acme.com"
    assert "Confirmed" in svc.emails[0]["subject"]
    assert "works" in svc.emails[0]["body"]


def test_accepting_their_own_time_is_answered_too(monkeypatch):
    svc, reqs, told = _svc(monkeypatch, {"verdict": "countered", "counter": "3pm",
                                         "counter_time": "15:00", "counter_day": 0})
    svc.handle(_req(), MSG)

    assert len(svc.emails) == 1
    assert "Confirmed" in svc.emails[0]["subject"]


def test_the_joining_link_is_in_the_words_not_only_the_invite(monkeypatch):
    svc, reqs, _ = _svc(monkeypatch, {"verdict": "picked", "index": 0})
    svc.handle(_req(), MSG)

    assert "http://meet" in svc.emails[0]["body"]


def test_a_booking_nobody_was_told_about_is_not_reported_as_done(monkeypatch):
    """Both sides believe something different, and only the founder can fix it."""
    svc, reqs, told = _svc(monkeypatch, {"verdict": "picked", "index": 0}, calendar={})
    svc._send_email = lambda req, subject, body: {"type": "tool_action_draft"}
    svc.handle(_req(), MSG)

    assert "Nothing reached them" in told[0]
    assert "they do not know" in told[0]


def test_an_invite_sent_but_a_confirmation_pending_says_which(monkeypatch):
    svc, reqs, told = _svc(monkeypatch, {"verdict": "picked", "index": 0})
    svc._send_email = lambda req, subject, body: {"type": "tool_action_draft"}
    svc.handle(_req(), MSG)

    assert "Google sent them the invite" in told[0]
    assert "waiting on your approval" in told[0]


# ── Inside the conversation, not beside it ───────────────────────────────────
#
# The `thread_id` column was written in migration 107 for exactly this and then never
# wired, so every message opened its own thread: they ask "can we do 3:30?" and the answer
# arrives under its own heading, unconnected to what they wrote. It also lands where a
# cold message lands - which for a plain, machine-timed email to a personal address is
# often Promotions, and an assistant whose replies go to Promotions is not an assistant.

def _sending(monkeypatch, *, thread_id=None, result_thread="th-new"):
    from app.agents.ceo.agent import CeoAgent
    import app.repositories.integration_repository as int_mod

    calls = []
    reqs = _Requests()
    svc = SchedulingReplyService(requests=reqs, avail=_Avail())
    svc._tell_founder = lambda r, line: None

    monkeypatch.setattr(int_mod, "IntegrationRepository", lambda: object())
    monkeypatch.setattr(CeoAgent, "_scheduling_sender",
                        lambda self: {"account_ref": "me@gmail.com",
                                      "address": "me@gmail.com", "autosend": True})
    monkeypatch.setattr(CeoAgent, "_auto_send_result",
                        lambda self, provider, action_name, label, props, **k: (
                            calls.append((action_name, props))
                            or ({}, {"type": "tool_action_sent",
                                     "thread_id": result_thread})))
    return svc, reqs, calls


def test_the_first_message_opens_a_thread(monkeypatch):
    svc, reqs, calls = _sending(monkeypatch)
    svc._send_email(_req(thread_id=None), "Coffee?", "body")

    action_name, props = calls[0]
    assert action_name == "gmail-send-email"
    assert props["subject"] == "Coffee?"


def test_every_later_message_replies_into_it(monkeypatch):
    svc, reqs, calls = _sending(monkeypatch)
    svc._send_email(_req(thread_id="th-abc"), "Confirmed: 3:30 PM", "body")

    action_name, props = calls[0]
    assert action_name == "email.reply_to_thread"
    assert props["thread_id"] == "th-abc"
    assert props["recipient_email"] == "sarah@acme.com"


def test_the_thread_is_recorded_when_a_send_opens_one(monkeypatch):
    svc, reqs, _ = _sending(monkeypatch, result_thread="th-new")
    svc._send_offer(_req(thread_id=None))

    (_, _, kw), = reqs.did("mark_sent")
    assert kw["thread_id"] == "th-new"


def test_a_confirmation_lands_in_the_offer_thread(monkeypatch):
    """The end-to-end of it: they replied to "Coffee?", so the answer belongs there."""
    svc, reqs, calls = _sending(monkeypatch)
    svc._confirm_booking(_req(thread_id="th-abc"), BASE, {"hangoutLink": "http://meet"})

    action_name, props = calls[0]
    assert action_name == "email.reply_to_thread"
    assert "http://meet" in props["message_body"]


# ── With the gate off, it asks - it does not go quiet ────────────────────────
#
# This branch used to call `_prepare_tool_action`, whose `tool_action_draft` envelope is
# rendered only by the chat stream. Everything in this file runs from a background sweep,
# where there is no chat turn - so the offer was written, the row stayed `pending_send`,
# and nothing showed it to anybody. It was invisible only because the gate happened to be
# ON. Turning a permission off should make Alex ask, not make him disappear.

def _gate_off(monkeypatch, raise_ok=True):
    from app.agents.ceo.agent import CeoAgent
    import app.repositories.integration_repository as int_mod
    import app.services.workflow.approval_service as appr_mod

    raised = []
    monkeypatch.setattr(int_mod, "IntegrationRepository", lambda: object())
    monkeypatch.setattr(CeoAgent, "_scheduling_sender",
                        lambda self: {"account_ref": "me@x.com", "address": "me@x.com",
                                      "autosend": False})
    monkeypatch.setattr(CeoAgent, "_prepare_tool_action",
                        lambda self, a: (_ for _ in ()).throw(
                            AssertionError("chat action from a background sweep")))

    class Approvals:
        def request_approval(self, company_id, *, title, type, payload, **kw):
            if not raise_ok:
                return None
            raised.append({"type": type, "payload": payload})
            return {"id": "ap1"}

    monkeypatch.setattr(appr_mod, "ApprovalService", Approvals)
    svc = SchedulingReplyService(requests=_Requests(), avail=_Avail())
    svc._tell_founder = lambda r, line: None
    return svc, raised


def test_a_held_offer_becomes_a_row_a_person_can_see(monkeypatch):
    svc, raised = _gate_off(monkeypatch)
    action = svc._send_email(_req(thread_id="th-1"), "Coffee?", "body")

    assert action["type"] == "tool_action_pending_approval"
    assert raised[0]["type"] == "scheduling_offer"
    assert raised[0]["payload"]["thread_id"] == "th-1"


def test_the_settled_account_travels_with_it(monkeypatch):
    """What the founder approves has to be what goes out, including who it is from."""
    svc, raised = _gate_off(monkeypatch)
    svc._send_email(_req(reply_account_ref="work@ours.com",
                         reply_from="work@ours.com"), "Coffee?", "body")

    assert raised[0]["payload"]["reply_account_ref"] == "work@ours.com"


def test_a_held_offer_is_not_reported_as_sent(monkeypatch):
    """`offered` while the message sits in a queue has the reply matcher hunting for
    answers to a question nobody has been asked."""
    svc, raised = _gate_off(monkeypatch)
    assert svc._send_offer(_req()) is False
    assert svc._requests.did("mark_sent") == []


def test_an_approval_that_could_not_be_raised_is_an_error(monkeypatch):
    svc, _ = _gate_off(monkeypatch, raise_ok=False)
    assert svc._send_email(_req(), "Coffee?", "body")["type"] == "error"


def test_the_row_is_marked_sent_only_when_the_approval_executes():
    import inspect

    from app.services.workflow.approval_service import ApprovalService

    src = inspect.getsource(ApprovalService._execute_scheduling_offer)
    assert "mark_sent" in src
    assert 'status") != "sent"' in src        # and never on a failed send
