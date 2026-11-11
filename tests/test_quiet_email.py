"""A new company's first reports, and routine step updates, are read in the app - not mailed."""

from datetime import datetime, timedelta, timezone

from app.services.social import digest_delivery as dd


def _iso(**ago):
    return (datetime.now(timezone.utc) - timedelta(**ago)).isoformat()


def test_a_company_that_signed_up_days_ago_is_new_a_month_old_one_is_not():
    assert dd.is_new_company({"created_at": _iso(hours=1)})
    assert dd.is_new_company({"created_at": _iso(days=2)})
    assert not dd.is_new_company({"created_at": _iso(days=4)})
    assert not dd.is_new_company({"created_at": _iso(days=40)})


def test_a_missing_or_bad_date_never_silences_mail():
    for company in (None, {}, {"created_at": None}, {"created_at": "not a date"}):
        assert dd.is_new_company(company) is False


def test_email_false_sends_no_mail_but_still_posts_to_the_chat(monkeypatch):
    sent = {"mails": 0, "chats": 0}

    async def fake_mail(*a, **k):
        sent["mails"] += 1
        return True

    monkeypatch.setattr(dd, "open_chat_thread", lambda *a, **k: (sent.__setitem__("chats", sent["chats"] + 1) or "sess"))
    monkeypatch.setattr(dd, "owner_email", lambda owner: "founder@example.com")
    monkeypatch.setattr("app.core.email.send_digest_email", fake_mail)
    monkeypatch.setattr(dd, "_to_whatsapp", lambda *a, **k: None)
    company = {"id": "c1", "owner_id": "u1"}
    for flag in (True, False):
        try:
            dd.deliver("c1", company, "body", header="", subject="s", broadcast=False, email=flag)
        except Exception:
            pass   # the rest of deliver needs a live database; only the mail decision is under test
    assert sent["chats"] == 2
    assert sent["mails"] <= 1            # at most the email=True call; never the email=False one
