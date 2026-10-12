"""Whether this server can get a mail out, said from the server itself (/health/mail).

Production wrote a morning briefing and an update every day and mailed neither. Every
sender catches its own failure and returns False, so nothing recorded it; the mail that
did arrive had been sent from a laptop during tests. These cover the two things the route
reads: how far a mail would get from this machine, and how the real sends have fared.
"""
import asyncio
import smtplib

import pytest

from app.core import email


class Server:
    """An SMTP server that answers as it is told to."""

    opened = 0

    def __init__(self, host, port, timeout=None):
        type(self).opened += 1
        if self.unreachable:
            raise TimeoutError("timed out")

    unreachable = False
    refuses = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ehlo(self):
        pass

    def starttls(self):
        pass

    def login(self, user, password):
        if self.refuses:
            raise self.refuses


@pytest.fixture
def server(monkeypatch):
    Server.opened, Server.unreachable, Server.refuses = 0, False, None
    monkeypatch.setattr(smtplib, "SMTP", Server)
    monkeypatch.setattr(email, "SMTP_USER", "alex@northwind.example")
    monkeypatch.setattr(email, "SMTP_PASSWORD", "app-password")
    monkeypatch.setattr(email, "SMTP_FROM", "alex@northwind.example")
    email._route.clear()
    yield Server
    email._route.clear()


def test_a_mail_that_would_go_out_says_so(server):
    found = email.mail_route()
    assert (found["configured"], found["reached"], found["signed_in"]) == (True, True, True)
    assert found["why"] == ""


def test_a_server_with_no_mail_account_says_that_and_knocks_on_nothing(server, monkeypatch):
    monkeypatch.setattr(email, "SMTP_PASSWORD", "")
    found = email.mail_route()
    assert (found["configured"], found["reached"], found["signed_in"]) == (False, False, False)
    assert found["why"] == "no mail account is configured on this server"
    assert server.opened == 0


def test_a_blocked_mail_port_is_told_apart_from_a_refused_password(server):
    """Both end as "the briefing did not arrive", and are fixed in different places."""
    server.unreachable = True
    blocked = email.mail_route()
    assert (blocked["reached"], blocked["signed_in"]) == (False, False)
    assert blocked["why"] == "TimeoutError: timed out"

    email._route.clear()
    server.unreachable = False
    server.refuses = smtplib.SMTPAuthenticationError(
        535, b"5.7.8 Username and Password not accepted for alex@northwind.example")
    refused = email.mail_route()
    assert (refused["reached"], refused["signed_in"]) == (True, False)
    assert refused["why"].startswith("SMTPAuthenticationError: (535")
    # the route is open to anyone: why it failed never names an address
    assert "northwind" not in refused["why"] and "<address>" in refused["why"]


def test_the_answer_is_kept_so_the_open_route_cannot_be_used_to_knock_on_the_mail_server(server):
    first = email.mail_route()
    again = email.mail_route()
    assert server.opened == 1 and again == first
    assert email.mail_route(fresh_for=0)["checked_at"] and server.opened == 2


def test_real_sends_are_counted_whether_they_went_or_not(monkeypatch):
    class Mailer:
        fails = None
        config = "kept reachable"

        async def send_message(self, message, template_name=None):
            if self.fails:
                raise self.fails
            return "sent"

    monkeypatch.setattr(email, "_sends", {"attempted": 0, "sent": 0, "last_sent_at": "",
                                          "last_error": "", "last_error_at": ""})
    mailer = Mailer()
    counted = email._Counted(mailer)
    assert counted.config == "kept reachable"            # everything else is the mailer's own
    assert asyncio.run(counted.send_message("m", template_name="digest.html")) == "sent"
    mailer.fails = ConnectionError("Timed out connecting to smtp.example.com on port 587 "
                                   "for founder@northwind.example")
    with pytest.raises(ConnectionError):                  # the sender still sees its failure
        asyncio.run(counted.send_message("m", template_name="digest.html"))
    sends = email.mail_sends()
    assert (sends["attempted"], sends["sent"]) == (2, 1)
    assert sends["last_sent_at"] and sends["last_error_at"]
    assert sends["last_error"] == ("ConnectionError: Timed out connecting to smtp.example.com "
                                   "on port 587 for <address>")
