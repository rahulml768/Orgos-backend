"""What the delivery report is allowed to claim.

`deliver()` returns a dict of which channels took the digest, and callers log it - it is the
only record of where an unprompted message actually went. Nobody re-checks it, which is
exactly why it has to be true.

Measured, in a real run: the SMTP server answered `535 Username and Password not accepted`
and the same second's log line read `{'slack': True, 'email': True, 'whatsapp': True}`.
`send_digest_email` catches its own failures and reports them by RETURNING False, so a
rejected login came back to the caller as a clean call with no exception - and the caller
was checking for an exception.

A channel that reports success it did not have is worse than one that fails loudly, because
a loud failure gets fixed and a quiet one becomes "the emails just stopped, we don't know
when".
"""

from __future__ import annotations

import pytest

from app.services.social import digest_delivery as dd


@pytest.fixture
def wired(monkeypatch):
    state = {"email_ok": True, "raise": None, "sent_to": []}

    async def fake_send(to, subject, body, **kw):
        state["sent_to"].append(to)
        if state["raise"]:
            raise RuntimeError(state["raise"])
        return state["email_ok"]

    monkeypatch.setattr("app.core.email.send_digest_email", fake_send)
    monkeypatch.setattr(dd, "owner_email", lambda oid: "founder@example.com")
    monkeypatch.setattr(dd, "owner_phone", lambda oid: "")          # WhatsApp out of scope
    monkeypatch.setattr(dd, "open_chat_thread", lambda *a, **kw: "")
    monkeypatch.setattr(dd, "_to_whatsapp", lambda *a, **kw: None)
    return state


def run(company=None):
    return dd.deliver("co-1", company or {"id": "co-1", "owner_id": "u-1"}, "body",
                      header="h", subject="s", save_in_app=False)


# ── The report has to match what happened ───────────────────────────────────────

def test_a_delivered_email_is_reported_as_delivered(wired):
    assert run()["email"] is True
    assert wired["sent_to"] == ["founder@example.com"]


def test_a_refused_login_is_not_reported_as_delivered(wired):
    """The measured failure. No exception is raised - the mailer returns False - so a
    caller checking only for exceptions records a success it never had."""
    wired["email_ok"] = False
    assert run()["email"] is False


def test_a_raising_mailer_is_not_reported_as_delivered(wired):
    wired["raise"] = "connection reset"
    assert run()["email"] is False


def test_a_failure_does_not_take_down_the_other_channels(wired):
    """Email is one of four. A digest that reached Slack and the app must still say so -
    the point of the fan-out is that no single channel can lose the message."""
    wired["raise"] = "boom"
    out = run()
    assert out["email"] is False
    assert "slack" in out and "whatsapp" in out          # still a complete report


def test_no_email_address_is_not_a_delivery(wired, monkeypatch):
    monkeypatch.setattr(dd, "owner_email", lambda oid: "")
    out = run()
    assert out["email"] is False
    assert wired["sent_to"] == []


def test_the_return_value_is_what_is_checked():
    """Pinned in the source as well as in behaviour: the bug was a call whose result was
    discarded, and that reads as correct at a glance."""
    import inspect

    src = inspect.getsource(dd.deliver)
    assert "sent[\"email\"] = bool(ok)" in src
    assert "sent[\"email\"] = True" not in src


def test_an_email_failure_is_logged_loudly():
    """It was `log.debug`. A channel that stopped working weeks ago looks identical to one
    that was never configured when the only trace is at debug level."""
    import inspect

    src = inspect.getsource(dd.deliver)
    assert "log.warning(f\"digest owner email failed" in src


# ── When SMTP is not a way out, the founder's connected Gmail is ───────────────

@pytest.fixture
def gmail(monkeypatch):
    """The connected Gmail, recorded: what was sent, to whom, and whether it was taken."""
    state = {"account": {"status": "connected", "account_ref": "acct-1"}, "ok": True, "calls": []}

    class Repo:
        def get_by_company_and_provider(self, company_id, provider):
            assert provider == "gmail"
            return state["account"]

    class Actions:
        async def execute(self, company_id, provider, action, props, **kw):
            state["calls"].append((provider, action, props, kw))
            return {"success": state["ok"], "error": None if state["ok"] else "quota"}

    monkeypatch.setattr("app.repositories.integration_repository.IntegrationRepository", Repo)
    monkeypatch.setattr("app.services.integrations.integration_action_service.IntegrationActionService", Actions)
    return state


def test_a_digest_smtp_cannot_send_goes_out_through_the_connected_gmail_to_the_founder(wired, gmail):
    wired["email_ok"] = False                        # Render blocks the SMTP ports
    out = dd.deliver("co-1", {"id": "co-1", "owner_id": "u-1"},
                     "Nothing needs you.\n\n*Done*\n- Sent the weekly report", header="h",
                     subject="Zavorik - morning briefing", kind="daily", save_in_app=False)
    assert out["email"] is True
    (provider, action, props, kw), = gmail["calls"]
    assert (provider, action) == ("gmail", "gmail-send-email") and kw == {"account_ref": "acct-1"}
    assert props["to"] == "founder@example.com" and props["bodyType"] == "html"
    assert "<html" in props["body"].lower() and "weekly report" in props["body"]


def test_a_digest_smtp_sent_never_touches_gmail(wired, gmail):
    run()
    assert gmail["calls"] == []


def test_without_a_connected_gmail_or_when_gmail_refuses_it_is_not_reported_as_delivered(wired, gmail):
    wired["email_ok"] = False
    gmail["account"] = None
    assert run()["email"] is False and gmail["calls"] == []
    gmail["account"] = {"status": "disconnected"}
    assert run()["email"] is False and gmail["calls"] == []
    gmail["account"], gmail["ok"] = {"status": "connected"}, False
    assert run()["email"] is False and len(gmail["calls"]) == 1


def test_the_digest_html_is_the_same_template_smtp_fills():
    from app.core.email import render_digest_html
    subject, html = render_digest_html("Acme - morning briefing", "Nothing needs you.\n\n*Done*\n- Did a thing",
                                       eyebrow="Morning briefing")
    assert subject and "Did a thing" in html and "Morning briefing" in html
