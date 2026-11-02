"""A lead writes back, and Sales owns what happens next.

What the director reads into the reply is a model's judgement and is checked live. These
cover what code decides around it: whose reply it is, what a reply does to the pipeline,
which dates can be offered, what is held for the founder, and what a booked call moves.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.services.departments import lead_replies as mod
from app.services.departments.lead_replies import LeadReplies, calendar, validated_move

NOW = datetime(2026, 10, 5, 9, tzinfo=timezone.utc)          # a Monday


# ── days are looked up, not worked out ──────────────────────────────────────

def test_every_day_says_its_weekday_and_which_week_it_is_in():
    lines = calendar(datetime(2026, 10, 4, 18, tzinfo=timezone.utc)).splitlines()   # a Sunday
    assert lines[0] == "2026-10-04 Sunday - the day they wrote"
    assert "2026-10-06 Tuesday - next week" in lines        # the week starts on Monday
    assert "2026-10-13 Tuesday - the week after next" in lines
    midweek = calendar(datetime(2026, 10, 7, tzinfo=timezone.utc)).splitlines()
    assert "2026-10-09 Friday - this week" in midweek
    assert "2026-10-13 Tuesday - next week" in midweek


def test_a_window_that_cannot_be_offered_is_dropped():
    out = validated_move({"move": "meeting", "stance": "interested", "earliest": "2026-10-01",
                          "latest": "2027-06-01", "duration_minutes": "400",
                          "summary": "wants  a\ncall"}, NOW)
    assert out["earliest"] == "" and out["latest"] == ""     # the past, and beyond the horizon
    assert out["duration_minutes"] == 120 and out["summary"] == "wants a call"
    swapped = validated_move({"move": "meeting", "earliest": "2026-10-14",
                              "latest": "2026-10-13"}, NOW)
    assert swapped["earliest"] == "2026-10-14" and swapped["latest"] == ""


def test_someone_who_opted_out_is_offered_nothing_whatever_the_move_said():
    out = validated_move({"move": "meeting", "stance": "opt_out"}, NOW)
    assert out["move"] == "nothing" and out["stance"] == "opt_out"


def test_an_unusable_read_is_an_answer_never_an_offer():
    for raw in ({}, None, {"move": "book_now", "stance": "keen"}):
        out = validated_move(raw, NOW)
        assert out["move"] == "answer" and out["stance"] == "interested"


def test_only_their_new_words_are_read():
    row = {"raw": {"TextBody": "Tuesday works.\n\nTom\n\nOn Fri, Rahul wrote:\n> take me off your list"}}
    assert mod.latest_words(row) == "Tuesday works.\n\nTom"


# ── the loop around one reply ───────────────────────────────────────────────

LEAD = {"id": "L1", "company_name": "Orbit Dental", "name": "Tom Reed", "status": "contacted",
        "notes": "Followed up."}
SENT = {"payload": {"lead_id": "L1", "subject": "Following up", "body": "Hi Tom"}}
DEPT = {"id": "d-sales", "name": "Sales"}


def row(**more):
    return {"id": "m1", "company_id": "co", "original_from": "tom@orbit.example",
            "original_to": "me@agentra.example", "forwarded_by": "me@agentra.example",
            "thread_id": "t1", "subject": "Re: Following up", "received_at": NOW.isoformat(),
            "raw": {"TextBody": "Could we do a call next week?"}, **more}


@pytest.fixture
def wired(monkeypatch):
    state = {"linked": [], "taken": [], "stance": [], "decide": {}, "offer": (None, "no hours"),
             "sent": SENT, "draft": {"draft_status": "drafted"}, "writers": []}
    monkeypatch.setattr(LeadReplies, "_lead", staticmethod(lambda cid, lid: dict(LEAD)))
    monkeypatch.setattr(LeadReplies, "_link", staticmethod(
        lambda cid, r, lead: state["linked"].append(r["id"])))
    monkeypatch.setattr(LeadReplies, "_last_sent", staticmethod(
        lambda cid, lid, before=None: state["sent"]))
    monkeypatch.setattr(LeadReplies, "_sales", staticmethod(
        lambda cid: ({"id": "co", "name": "Agentra"}, DEPT, {"name": "Dana"})))
    monkeypatch.setattr(LeadReplies, "_decide", lambda self, *a: state["decide"])
    monkeypatch.setattr(LeadReplies, "_record_stance", staticmethod(
        lambda cid, lead, move, now: state["stance"].append(move["stance"])))
    monkeypatch.setattr(LeadReplies, "_offer_times", staticmethod(
        lambda company, lead, r, move: state["offer"]))
    monkeypatch.setattr(LeadReplies, "_settle_identity", staticmethod(lambda r: None))
    monkeypatch.setattr(LeadReplies, "_reload", staticmethod(lambda r: r))
    monkeypatch.setattr(LeadReplies, "_take", staticmethod(
        lambda r, why, draft_status=None: state["taken"].append((why, draft_status))))

    def draft(self, r):
        state["writers"].append(self)
        return state["draft"]

    monkeypatch.setattr(mod.SalesReplyWriter, "draft", draft)
    return state


def test_a_reply_before_sales_ever_wrote_is_linked_and_left_to_the_founder(wired):
    wired["sent"] = None
    assert LeadReplies().handle("co", row(), "L1", NOW) == "linked"
    assert wired["linked"] == ["m1"] and wired["taken"] == [] and wired["writers"] == []


def test_a_message_the_scheduler_or_the_inbox_already_owns_is_only_linked(wired):
    assert LeadReplies().handle("co", row(attention_by="scheduling"), "L1", NOW) == "linked"
    assert LeadReplies().handle("co", row(draft_status="drafted"), "L1", NOW) == "linked"
    assert wired["taken"] == [] and len(wired["linked"]) == 2


def test_wanting_a_call_opens_the_scheduler_and_drafts_nothing(wired):
    wired["decide"] = {"move": "meeting", "stance": "interested", "summary": "wants a call"}
    wired["offer"] = ("req-9", "")
    assert LeadReplies().handle("co", row(), "L1", NOW) == "meeting"
    assert wired["writers"] == []
    assert wired["taken"] == [("Sales is offering times for a call (scheduling req-9)", "skipped")]


def test_a_call_with_no_times_to_offer_is_held_for_the_founder_with_the_reason(wired):
    wired["decide"] = {"move": "meeting", "stance": "interested", "summary": "wants a call"}
    wired["offer"] = (None, "no free time was found")
    wired["draft"] = {"draft_status": "needs_you", "unknowns": "which times to offer them"}
    assert LeadReplies().handle("co", row(), "L1", NOW) == "needs_founder"
    assert wired["writers"][0]._hold_for == (
        "which times to offer them - no free time was found")


def test_a_question_is_answered_by_the_writer_as_sales(wired):
    wired["decide"] = {"move": "answer", "stance": "interested", "summary": "asked for pricing"}
    assert LeadReplies().handle("co", row(), "L1", NOW) == "answered"
    by = wired["writers"][0]._approval_by()
    assert by == {"created_by": "Dana (Sales)", "department_id": "d-sales",
                  "title_prefix": "Sales reply to"}
    assert wired["taken"] == [("Sales drafted the reply (asked for pricing)", None)]


def test_a_draft_that_could_not_be_written_is_left_for_the_next_tick(wired):
    wired["decide"] = {"move": "answer", "stance": "interested"}
    wired["draft"] = {"failed": "no draft"}
    assert LeadReplies().handle("co", row(), "L1", NOW) == "failed"
    assert wired["taken"] == []                # not marked: the sweep comes back to it


def test_nothing_to_reply_is_recorded_and_closed(wired):
    wired["decide"] = {"move": "nothing", "stance": "opt_out", "summary": "take me off"}
    assert LeadReplies().handle("co", row(), "L1", NOW) == "noted"
    assert wired["stance"] == ["opt_out"] and wired["writers"] == []
    assert wired["taken"][0][1] == "skipped"


def test_the_held_draft_says_what_only_the_founder_can_give(monkeypatch):
    from app.services.inbox.inbound_reply_service import InboundReplyService
    monkeypatch.setattr(InboundReplyService, "_write", lambda self, r: {
        "subject": "Re: x", "body": "Let me know which times work.", "answers": True,
        "unknowns": ""})
    held = mod.SalesReplyWriter(LEAD, "note", "d", "Dana", hold_for="which times to offer")
    assert held._write({}) == {"subject": "Re: x", "body": "Let me know which times work.",
                               "answers": False, "unknowns": "which times to offer"}
    free = mod.SalesReplyWriter(LEAD, "note", "d", "Dana")
    assert free._write({})["answers"] is True


def test_the_writer_is_told_what_sales_knows_before_the_email(monkeypatch):
    from app.services.inbox.inbound_reply_service import InboundReplyService
    monkeypatch.setattr(InboundReplyService, "_as_prompt", lambda self, r: "THE EMAIL")
    note = LeadReplies._sales_note(LEAD, SENT, {"move": "answer"}, {"name": "Dana"})
    text = mod.SalesReplyWriter(LEAD, note, "d", "Dana")._as_prompt({})
    assert text.index("THIS IS A SALES LEAD") < text.index("THE EMAIL")
    assert "Orbit Dental | stage contacted | contact Tom Reed" in text
    assert "WHAT WE LAST SENT THEM (subject: Following up)" in text


# ── what a reply does to the pipeline ───────────────────────────────────────

class _Leads:
    def __init__(self, lead):
        self.lead, self.moves, self.patches = lead, [], []

    def find_by_email(self, cid, email):
        return self.lead

    def advance_stage(self, lead_id, cid, stage, **k):
        self.moves.append(stage)
        return {"ok": True}

    def update(self, lead_id, cid, patch):
        self.patches.append(patch)
        return patch


def _worker(lead):
    from app.services.outreach.sales_event_worker import SalesEventWorker

    w = SalesEventWorker.__new__(SalesEventWorker)
    w._leads = _Leads(lead)
    w._conversations = type("C", (), {"for_lead": lambda *a, **k: None})()
    w._messages = type("M", (), {"record": lambda *a, **k: None})()
    return w


def _reply(received="2026-10-05T08:00:00+00:00"):
    return {"type": "reply_received", "company_id": "co", "provider": "inbox",
            "payload": {"from": "tom@orbit.example", "subject": "Re: hi", "body": "ok",
                        "received_at": received}}


def test_a_reply_moves_a_contacted_lead_forward_and_counts_as_a_touch():
    w = _worker({"id": "L1", "status": "contacted"})
    assert w._handle(_reply())["status"] == "processed"
    assert w._leads.moves == ["replied"]
    assert w._leads.patches == [{"last_touch_at": "2026-10-05T08:00:00+00:00"}]


def test_a_reply_never_moves_a_lead_backwards_but_is_still_a_touch():
    for stage in ("replied", "meeting", "proposal"):
        w = _worker({"id": "L1", "status": stage})
        w._handle(_reply())
        assert w._leads.moves == [] and len(w._leads.patches) == 1


# ── a booked call is a pipeline fact ────────────────────────────────────────

def test_a_meeting_booked_with_a_lead_is_recorded_and_moves_the_stage(monkeypatch):
    from app.repositories import deal_repository, lead_repository
    from app.services.scheduling.scheduling_reply_service import SchedulingReplyService

    leads, booked = _Leads({"id": "L1", "status": "replied"}), []
    monkeypatch.setattr(lead_repository, "LeadRepository", lambda: leads)
    monkeypatch.setattr(deal_repository, "MeetingRepository", lambda: type(
        "M", (), {"book": lambda self, cid, **k: booked.append(k) or {"id": "mt"}})())
    when = NOW + timedelta(days=2)
    SchedulingReplyService._onto_the_pipeline(
        {"company_id": "co", "contact_email": "tom@orbit.example", "purpose": "a call"},
        when, {"id": "gcal-1"})
    assert leads.moves == ["meeting"]
    assert booked[0]["lead_id"] == "L1" and booked[0]["provider"] == "google_calendar"
    assert booked[0]["provider_event_ref"] == "gcal-1"


def test_a_meeting_with_someone_who_is_not_a_lead_touches_no_pipeline(monkeypatch):
    from app.repositories import deal_repository, lead_repository
    from app.services.scheduling.scheduling_reply_service import SchedulingReplyService

    leads, booked = _Leads(None), []
    monkeypatch.setattr(lead_repository, "LeadRepository", lambda: leads)
    monkeypatch.setattr(deal_repository, "MeetingRepository", lambda: type(
        "M", (), {"book": lambda self, cid, **k: booked.append(k)})())
    SchedulingReplyService._onto_the_pipeline(
        {"company_id": "co", "contact_email": "friend@x.example"}, NOW, {})
    assert leads.moves == [] and booked == []


def test_an_offer_sales_opened_is_raised_as_sales(monkeypatch):
    from app.services.scheduling.scheduling_reply_service import SchedulingReplyService
    monkeypatch.setattr(LeadReplies, "_sales", staticmethod(
        lambda cid: ({}, DEPT, {"name": "Dana"})))
    assert SchedulingReplyService._raised_by({"company_id": "co", "created_by": "sales"}) == {
        "created_by": "Dana (Sales)", "department_id": "d-sales"}
    assert SchedulingReplyService._raised_by({"company_id": "co", "created_by": "alex"}) == {
        "created_by": "Alex"}


def test_a_time_they_ask_for_is_never_held_for_hours_nobody_recorded(monkeypatch):
    from app.services.hiring import scheduling
    from app.services.scheduling.scheduling_reply_service import SchedulingReplyService

    late = datetime(2026, 10, 10, 17, 30, tzinfo=timezone.utc)      # Saturday 23:00 in Kolkata
    req = {"company_id": "co", "timezone": "Asia/Kolkata", "contact_email": "tom@orbit.example"}
    svc = SchedulingReplyService.__new__(SchedulingReplyService)
    base = {"timezone": "Asia/Kolkata", "configured": True, "work_start": "10:00",
            "work_end": "18:00", "work_days": [0, 1, 2, 3, 4]}
    monkeypatch.setattr(scheduling.HiringSchedulingService, "get",
                        lambda self, cid: {**base, "hours_recorded": False})
    assert svc._outside_working_hours(req, late) == ""             # taken, not held
    monkeypatch.setattr(scheduling.HiringSchedulingService, "get",
                        lambda self, cid: {**base, "hours_recorded": True})
    assert "11:00 PM" in svc._outside_working_hours(req, late)     # an owner's own hours hold


# ── the part of the day they asked for ──────────────────────────────────────

def test_an_afternoon_on_two_days_is_searched_as_two_afternoons():
    from app.services.departments.lead_replies import search_windows
    move = {"earliest": "2026-10-06", "latest": "2026-10-07", "part_of_day": "afternoon"}
    assert search_windows(move, "Asia/Kolkata", NOW) == [
        ("2026-10-06T12:00:00+05:30", "2026-10-06T17:00:00+05:30"),
        ("2026-10-07T12:00:00+05:30", "2026-10-07T17:00:00+05:30")]
    # days alone are one window; nothing named at all is "whenever is free"
    assert search_windows({"earliest": "2026-10-06", "latest": "2026-10-07"}, "Asia/Kolkata", NOW) == [
        ("2026-10-06", "2026-10-07")]
    assert search_windows({"earliest": "", "latest": ""}, "Asia/Kolkata", NOW) == [(None, None)]


def test_a_part_of_the_day_with_no_day_looks_across_the_coming_week():
    from app.services.departments.lead_replies import search_windows
    windows = search_windows({"earliest": "", "latest": "", "part_of_day": "evening"}, None, NOW)
    assert len(windows) == 7
    assert windows[0] == ("2026-10-06T17:00:00+00:00", "2026-10-06T21:00:00+00:00")   # from tomorrow


def test_both_days_they_named_are_offered_not_three_times_on_the_first():
    from app.services.departments.lead_replies import spread_across
    tue = ["2026-10-06T12:00", "2026-10-06T14:00", "2026-10-06T15:30"]
    wed = ["2026-10-07T12:00", "2026-10-07T14:00"]
    assert spread_across([tue, wed], 3) == ["2026-10-06T12:00", "2026-10-06T14:00", "2026-10-07T12:00"]
    assert spread_across([[], wed], 3) == wed
    assert spread_across([], 3) == []


def test_only_a_part_of_the_day_that_was_named_is_kept():
    assert validated_move({"move": "meeting", "part_of_day": "Afternoon"}, NOW)["part_of_day"] == "afternoon"
    for said in ("any", "", None, "after lunch"):
        assert validated_move({"move": "meeting", "part_of_day": said}, NOW)["part_of_day"] == ""
