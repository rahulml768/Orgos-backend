"""An invitation nobody receives is not an invitation - it is a row.

`offer()` generated times, reserved them, and returned `/interview/{token}` - and nothing
anywhere put that link in front of the candidate. So a booking link existed, the person it
was for had no way of knowing, and the stage sat at `screened` looking exactly like
scheduling was under way.

That is the same shape as two other bugs this codebase has had: a state written that
nothing reads. The tests here are mostly about the difference between "written" and
"sent", because from inside the company those two look identical until somebody wonders
why a candidate never replied.
"""

from datetime import datetime, timedelta, timezone

from app.services.hiring.interview_invite_service import InterviewInviteService

BASE = datetime(2026, 9, 1, 4, 30, tzinfo=timezone.utc)     # 10:00 IST


def _svc(monkeypatch, *, email="cand@x.com", frontend="https://app.agentra.live",
         mail_ok=True):
    import app.core.config as config
    import app.core.email as mailer
    import app.services.hiring.scheduling as sched

    sent = []
    svc = InterviewInviteService.__new__(InterviewInviteService)

    async def fake_send(to, name, role, company, **kw):
        sent.append({"to": to, "name": name, "role": role, "company": company, **kw})
        return mail_ok

    monkeypatch.setattr(config, "FRONTEND_URL", frontend)
    monkeypatch.setattr(mailer, "FRONTEND_URL", frontend, raising=False)
    monkeypatch.setattr(mailer, "send_interview_invite_email", fake_send)
    monkeypatch.setattr(sched.HiringSchedulingService, "get",
                        lambda self, cid: {"timezone": "Asia/Kolkata"})

    import app.repositories.company_repository as co_mod
    import app.repositories.requisition_repository as req_mod
    monkeypatch.setattr(co_mod.CompanyRepository, "get_by_id",
                        lambda self, i: {"name": "Agentra"})
    monkeypatch.setattr(req_mod.RequisitionRepository, "get_by_id",
                        lambda self, i: {"title": "Backend Engineer"})

    cand = {"id": "c1", "name": "Priya Nair", "profile": {"email": email} if email else {}}
    row = {"id": "i1", "token": "tok123", "requisition_id": "r1",
           "options": [BASE.isoformat(), (BASE + timedelta(days=1)).isoformat()],
           "expires_at": (BASE + timedelta(days=10)).isoformat(),
           "note": "45 minutes with the team"}
    return svc, cand, row, sent


# ── It actually goes ─────────────────────────────────────────────────────────

def test_the_candidate_is_sent_the_link(monkeypatch):
    svc, cand, row, sent = _svc(monkeypatch)

    assert svc._email_invite("co1", cand, row) is True
    assert sent[0]["to"] == "cand@x.com"
    assert sent[0]["booking_url"] == "https://app.agentra.live/interview/tok123"


def test_the_times_are_in_the_email_not_only_behind_the_link(monkeypatch):
    """A bare "click here to book" from a company they applied to reads like phishing."""
    svc, cand, row, sent = _svc(monkeypatch)
    svc._email_invite("co1", cand, row)

    assert sent[0]["slots"] == ["Tue 1 Sep, 10:00 AM", "Wed 2 Sep, 10:00 AM"]
    assert sent[0]["timezone_label"] == "Asia/Kolkata"


def test_times_are_shown_in_the_companys_zone_not_the_servers(monkeypatch):
    svc, cand, row, sent = _svc(monkeypatch)
    svc._email_invite("co1", cand, row)

    # 04:30 UTC is 10:00 in Asia/Kolkata. Rendering it as 4:30 would offer somebody a
    # time that is not the time.
    assert "10:00 AM" in sent[0]["slots"][0]


def test_the_expiry_is_stated(monkeypatch):
    """An invitation that quietly lapses leaves somebody believing they are still in it."""
    svc, cand, row, sent = _svc(monkeypatch)
    svc._email_invite("co1", cand, row)

    assert sent[0]["expires_on"].startswith("Fri 11 Sep")


def test_the_role_and_company_are_named(monkeypatch):
    svc, cand, row, sent = _svc(monkeypatch)
    svc._email_invite("co1", cand, row)

    assert sent[0]["role"] == "Backend Engineer"
    assert sent[0]["company"] == "Agentra"
    assert sent[0]["name"] == "Priya"


# ── When it does not go, it says so ──────────────────────────────────────────

def test_a_candidate_with_no_address_is_not_reported_as_told(monkeypatch):
    svc, cand, row, sent = _svc(monkeypatch, email="")

    assert svc._email_invite("co1", cand, row) is False
    assert sent == []


def test_a_localhost_app_url_sends_nothing(monkeypatch):
    """A link that resolves only on our own server looks like the way in and opens
    nothing."""
    svc, cand, row, sent = _svc(monkeypatch, frontend="http://localhost:3000")

    assert svc._email_invite("co1", cand, row) is False
    assert sent == []


def test_a_refused_send_is_false_not_silence(monkeypatch):
    svc, cand, row, sent = _svc(monkeypatch, mail_ok=False)

    assert svc._email_invite("co1", cand, row) is False
    assert len(sent) == 1          # it was attempted, and it failed


def test_a_missing_role_or_company_still_sends(monkeypatch):
    """Details we could not look up are not a reason to leave somebody uninvited."""
    import app.repositories.requisition_repository as req_mod

    svc, cand, row, sent = _svc(monkeypatch)
    monkeypatch.setattr(req_mod.RequisitionRepository, "get_by_id",
                        lambda self, i: None)

    assert svc._email_invite("co1", cand, row) is True
    assert sent[0]["role"] == "the role"


# ── The caller cannot mistake written for sent ───────────────────────────────

def test_offer_reports_whether_it_reached_them(monkeypatch):
    """`sent` is the field a recruiter's screen has to believe, not `offered`."""
    import inspect

    src = inspect.getsource(InterviewInviteService.offer)
    assert '"sent"' in src and "needs_sending" in src


def test_the_hiring_step_does_not_call_an_unsent_invite_automatic():
    import inspect

    from app.services.hiring import automation

    src = inspect.getsource(automation._offer_interview_times)
    assert 'if not result.get("sent")' in src
    assert '"auto": False' in src
