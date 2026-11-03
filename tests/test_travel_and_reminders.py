"""Two things the diary was missing.

TRAVEL. A booking confirmation is the one email that already contains everything a
calendar entry needs and never became one - so the diary said Tuesday was free while a
boarding pass said otherwise, and everything reading that diary was wrong about Tuesday in
the same way, including what scheduling now offers to strangers.

REMINDERS. The founder gets a brief two hours out. Nobody reminded the person on the other
side, who agreed to a time days ago and has not thought about it since.

The travel tests are almost all about the QUOTE CHECK, because that is the only thing
standing between "read from the email" and "produced by a model" - and this codebase has
already been bitten twice by the second one.
"""

from datetime import datetime, timedelta, timezone

from app.services.scheduling.meeting_reminder_service import MeetingReminderService, reminder_text
from app.services.travel_ingest_service import TravelIngest

SOON = datetime.now(timezone.utc) + timedelta(days=5)
BODY = ("Your flight is confirmed.\n"
        "Departs: 22 August 2026 at 09:40 (IST)\n"
        "BA138 DEL-LHR\nRef: XY12ZZ")


def _mail(body=BODY, subject="Booking confirmation", mid="e1"):
    return {"id": mid, "company_id": "co1", "original_from": "no-reply@airline.com",
            "subject": subject, "raw": {"TextBody": body}}


def _item(**over):
    return {"id": "e1", "is_booking": True, "kind": "flight",
            "title": "Flight BA138 DEL-LHR", "starts_at": SOON.isoformat(),
            "ends_at": None, "tz": "Asia/Kolkata", "location": "DEL",
            "reference": "XY12ZZ", "quoted": "Departs: 22 August 2026 at 09:40", **over}


def _svc(monkeypatch, written=None):
    import app.services.scheduling.calendar_service as cal_mod

    made = written if written is not None else []

    class Cal:
        def create_item(self, company_id, data):
            made.append(data)
            return {"id": "c1"}

    monkeypatch.setattr(cal_mod, "CalendarService", Cal)
    svc = TravelIngest.__new__(TravelIngest)
    svc._memory = None
    return svc, made


# ── The check that makes travel safe ─────────────────────────────────────────

def test_a_quoted_time_that_is_in_the_email_is_accepted(monkeypatch):
    svc, _ = _svc(monkeypatch)
    assert svc._verify(_mail(), _item()) is True


def test_a_time_the_model_composed_is_thrown_away(monkeypatch):
    """The failure this whole check exists for. It parses, it looks deliberate, and it
    was never in the message."""
    svc, _ = _svc(monkeypatch)
    assert svc._verify(_mail(), _item(quoted="Departs: 30 August 2026 at 14:00")) is False


def test_line_wrapping_does_not_break_an_honest_quote(monkeypatch):
    """Mail wraps lines and uses non-breaking spaces; no model reproduces that exactly.
    A stricter check would reject every real quote and make itself useless."""
    svc, _ = _svc(monkeypatch)
    wrapped = _mail(body=BODY.replace("at 09:40", "at\n  09:40"))

    assert svc._verify(wrapped, _item()) is True


def test_the_subject_line_counts_as_the_message(monkeypatch):
    svc, _ = _svc(monkeypatch)
    mail = _mail(body="See attached.", subject="Table at Rooh, 7:15pm on 21 Aug")

    assert svc._verify(mail, _item(quoted="7:15pm on 21 Aug")) is True


def test_no_quote_at_all_is_refused(monkeypatch):
    svc, _ = _svc(monkeypatch)
    assert svc._verify(_mail(), _item(quoted=None)) is False
    assert svc._verify(_mail(), _item(quoted="  ")) is False


def test_a_booking_in_the_past_is_a_receipt_not_a_diary_entry(monkeypatch):
    svc, _ = _svc(monkeypatch)
    gone = (datetime.now(timezone.utc) - timedelta(days=9)).isoformat()

    assert svc._verify(_mail(), _item(starts_at=gone)) is False


def test_a_date_years_out_is_refused(monkeypatch):
    svc, _ = _svc(monkeypatch)
    far = (datetime.now(timezone.utc) + timedelta(days=900)).isoformat()

    assert svc._verify(_mail(), _item(starts_at=far)) is False


def test_an_unreadable_start_is_refused(monkeypatch):
    svc, _ = _svc(monkeypatch)
    assert svc._verify(_mail(), _item(starts_at="next tuesday")) is False


# ── What gets written ────────────────────────────────────────────────────────

def test_a_booking_becomes_an_event_with_nobody_on_it(monkeypatch):
    """No attendees, deliberately: nothing here should ever invite anybody."""
    svc, made = _svc(monkeypatch)
    svc._write("co1", _mail(), _item())

    assert made[0]["content_type"] == "event"
    assert made[0]["metadata"]["attendees"] == []
    assert made[0]["metadata"]["kind"] == "travel"


def test_it_is_traceable_back_to_the_email(monkeypatch):
    """A wrong entry should be explainable, not just deletable."""
    svc, made = _svc(monkeypatch)
    svc._write("co1", _mail(), _item())

    assert made[0]["metadata"]["source_email_id"] == "e1"


def test_a_flight_blocks_longer_than_a_table(monkeypatch):
    svc, made = _svc(monkeypatch)
    svc._write("co1", _mail(), _item(kind="flight"))
    svc._write("co1", _mail(), _item(kind="restaurant"))

    assert made[0]["metadata"]["duration_minutes"] == 120
    assert made[1]["metadata"]["duration_minutes"] == 60


def test_a_stated_end_time_wins(monkeypatch):
    svc, made = _svc(monkeypatch)
    svc._write("co1", _mail(), _item(ends_at=(SOON + timedelta(hours=9)).isoformat()))

    assert made[0]["metadata"]["duration_minutes"] == 540


# ── Reminders: assembled, never composed ─────────────────────────────────────

def test_the_reminder_says_only_what_the_diary_knows():
    subject, body = reminder_text("Ritu Mittal", "Tue 18 Aug, 3:00 PM", 30,
                                  "https://meet.google.com/abc", "Asia/Kolkata")

    assert subject == "Tomorrow: Tue 18 Aug, 3:00 PM"
    assert "Hi Ritu," in body
    assert "30 minutes" in body and "Asia/Kolkata" in body
    assert "https://meet.google.com/abc" in body


def test_a_meeting_with_no_link_does_not_pretend_to_have_one():
    _, body = reminder_text("Sam", "Tue 18 Aug, 3:00 PM", 30, None, "UTC")
    assert "Joining link" not in body


def test_it_offers_a_way_out():
    """A reminder that cannot be answered is a reminder that produces a no-show anyway."""
    _, body = reminder_text("Sam", "Tue 18 Aug, 3:00 PM", 30, None, "UTC")
    assert "reply here" in body


def _rem(monkeypatch, attendees, *, meta=None, company=None):
    import app.repositories.company_repository as co_mod
    import app.services.social.digest_delivery as dd

    monkeypatch.setattr(co_mod.CompanyRepository, "get_by_id",
                        lambda self, i: company or {"name": "Agentra",
                                                    "website": "https://agentra.live"})
    monkeypatch.setattr(dd, "owner_email", lambda oid: "rahul@agentra.live")
    svc = MeetingReminderService.__new__(MeetingReminderService)
    svc._memory = None
    row = {"id": "m1", "title": "Coffee", "content_type": "event",
           "metadata": {"attendees": attendees, **(meta or {})}}
    return svc, row


def test_one_outside_guest_gets_reminded(monkeypatch):
    svc, row = _rem(monkeypatch, ["guest@acme.com"])
    assert svc._only_guest("co1", None, row) == "guest@acme.com"


def test_a_group_gets_nobody(monkeypatch):
    """A round of identical reminders is a mailing list the founder did not ask to run."""
    svc, row = _rem(monkeypatch, ["a@acme.com", "b@other.com"])
    assert svc._only_guest("co1", None, row) is None


def test_colleagues_get_nobody(monkeypatch):
    """They share the calendar. This would be noise."""
    svc, row = _rem(monkeypatch, ["dev@agentra.live"])
    assert svc._only_guest("co1", None, row) is None


def test_a_flight_has_nobody_to_remind(monkeypatch):
    svc, row = _rem(monkeypatch, ["guest@acme.com"], meta={"kind": "travel"})
    assert svc._only_guest("co1", None, row) is None


def test_an_empty_meeting_reminds_nobody(monkeypatch):
    svc, row = _rem(monkeypatch, [])
    assert svc._only_guest("co1", None, row) is None


# ── Not our own conversations ────────────────────────────────────────────────
#
# Caught on the first live run. Ritu replied "Ok around 3 :30." to an offer Alex had sent
# an hour earlier, and this wrote "Coffee with Rahul" into the diary as a confirmed
# appointment. The quote check passed and could not have failed - "3 :30" really is in the
# message. It asks whether the model INVENTED the time, which is not the same question as
# whether anybody confirmed anything.
#
# And it compounds: the phantom entry blocks that hour, the busy check reads it, and the
# next times offered to a stranger are wrong. Our own conversation, fed back as a fact.

def test_a_reply_from_somebody_we_are_scheduling_with_is_not_a_booking():
    ours = ({"ritu@x.com"}, set())
    assert TravelIngest._is_ours({"original_from": "Ritu@X.com "}, ours) is True


def test_a_reply_in_a_thread_we_started_is_not_a_booking():
    ours = (set(), {"thr-1"})
    assert TravelIngest._is_ours({"original_from": "a@b.com", "thread_id": "thr-1"},
                                 ours) is True


def test_a_real_confirmation_still_gets_through():
    ours = ({"ritu@x.com"}, {"thr-1"})
    assert TravelIngest._is_ours({"original_from": "no-reply@airline.com",
                                  "thread_id": "thr-9"}, ours) is False


def test_unreadable_scheduling_rows_stop_ingest_rather_than_risk_it():
    """We cannot tell ours from theirs, and the loop above is worse than a missed flight."""
    assert TravelIngest._is_ours({"original_from": "no-reply@airline.com"},
                                 ({"__unreadable__"}, set())) is True
