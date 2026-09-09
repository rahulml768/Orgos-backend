"""Arranging a meeting with somebody outside the company.

The tool that turns "set up coffee with Sarah next week" into a real email with real free
times in it - and, more importantly, into a ROW, so that "tuesday works" four days later
has something to resolve against.

Most of what is tested here is the refusing. Every step of this can improvise instead of
stopping, and each improvisation ends at a real person: an address assembled out of a name
reaches nobody or the wrong somebody, a guessed time zone offers a stranger 3am, a second
offer to someone already holding one makes whichever they answer a coin toss the founder
has to honour.
"""

from datetime import datetime, timedelta, timezone

from app.agents.ceo.agent import CeoAgent

BASE = datetime(2026, 9, 1, 10, 0, tzinfo=timezone.utc)


class _Requests:
    """The scheduling_requests table, in memory."""

    def __init__(self, existing=None, refuse_open=False):
        self.rows = list(existing or [])
        self.refuse_open = refuse_open
        self.sent, self.handed_back = [], []

    def open_for(self, company_id, email):
        return next((r for r in self.rows
                     if r["contact_email"] == email
                     and r["status"] in ("pending_send", "offered")), None)

    def open(self, company_id, **kw):
        if self.refuse_open:
            return None
        row = {"id": f"sr{len(self.rows) + 1}", "status": "pending_send",
               "expires_at": (BASE + timedelta(days=7)).isoformat(), **kw}
        self.rows.append(row)
        return row

    def mark_sent(self, rid, **kw):
        self.sent.append(rid)

    def hand_back(self, rid, why):
        self.handed_back.append((rid, why))


class _Avail:
    def __init__(self, slots=None, error=None, partial=False, busy=None):
        self._slots, self._error = slots, error
        self._partial, self._busy = partial, set(busy or [])

    def open_slots(self, company_id, *, duration_minutes=30, count=3,
                   earliest=None, latest=None, **kw):
        if self._error:
            return self._error
        return {"slots": list(self._slots or []), "timezone": "Asia/Kolkata",
                "calendar_checked": not self._partial}

    def filter_busy(self, company_id, times, duration):
        from app.services.scheduling.availability_service import _parse

        parsed = [_parse(t) for t in times]
        free = [t for t in parsed if t.isoformat() not in self._busy]
        taken = [t for t in parsed if t.isoformat() in self._busy]
        return free, taken, self._partial


def _agent(monkeypatch, *, requests=None, avail=None, send="draft"):
    """A CeoAgent with only the collaborators `_propose_meeting` reaches for.

    `send` is what `_prepare_tool_action` does: draft (needs approval), sent (a standing
    permission fired), or error (nothing left).
    """
    import app.repositories.scheduling_request_repository as req_mod
    import app.services.scheduling.availability_service as avail_mod

    reqs = requests or _Requests()
    monkeypatch.setattr(req_mod, "SchedulingRequestRepository", lambda: reqs)
    monkeypatch.setattr(avail_mod, "AvailabilityService",
                        lambda *a, **k: avail or _Avail(slots=[BASE.isoformat()]))

    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co1"

    outcomes = {
        "draft": ({"status": "draft_ready"}, {"type": "tool_action_draft"}),
        "sent": ({"success": True, "sent": True}, {"type": "tool_action_sent"}),
        "error": ({"success": False}, {"type": "error", "message": "gmail is down"}),
    }
    agent._prepare_tool_action = lambda a: outcomes[send]
    return agent, reqs


# ── Refusing to invent a person ──────────────────────────────────────────────

def test_a_name_is_not_an_address(monkeypatch):
    agent, reqs = _agent(monkeypatch)
    out, _ = agent._propose_meeting({"contact_email": "sarah", "purpose": "coffee"})

    assert out["needs"] == "contact_email"
    assert reqs.rows == []


def test_explicit_options_for_one_meeting_take_the_stateful_route():
    out = CeoAgent._meeting_proposal_from_message(
        "Send rahul.mittal@nucleoanalytics.com four options for a 30-minute coffee "
        "meeting now"
    )

    assert out == {
        "contact_email": "rahul.mittal@nucleoanalytics.com",
        "purpose": "coffee",
        "duration_minutes": 30,
    }


def test_an_ordinary_meeting_email_is_not_upgraded_to_scheduling():
    out = CeoAgent._meeting_proposal_from_message(
        "Email s@acme.com the product options we discussed during the meeting"
    )

    assert out is None


def test_an_address_with_no_real_domain_is_refused(monkeypatch):
    agent, reqs = _agent(monkeypatch)
    out, _ = agent._propose_meeting({"contact_email": "sarah@acme", "purpose": "coffee"})

    assert "needs" in out and reqs.rows == []


def test_purpose_is_required_because_the_email_says_it(monkeypatch):
    agent, _ = _agent(monkeypatch)
    out, _ = agent._propose_meeting({"contact_email": "s@acme.com", "purpose": "  "})

    assert "purpose" in out["error"]


# ── One conversation at a time ───────────────────────────────────────────────

def test_somebody_already_holding_an_offer_is_not_sent_a_second(monkeypatch):
    """Two live offers means whichever they answer is a coin toss we must honour."""
    held = _Requests(existing=[{"id": "sr9", "contact_email": "s@acme.com",
                                "status": "offered", "options": [BASE.isoformat()],
                                "created_at": "2026-08-28T09:00:00+00:00"}])
    agent, reqs = _agent(monkeypatch, requests=held)
    out, action = agent._propose_meeting({"contact_email": "S@Acme.com",
                                          "purpose": "coffee"})

    assert out["already_open"] is True
    assert out["previously_offered"] == [BASE.isoformat()]
    assert action["type"] == "scheduling_already_open"
    assert len(reqs.rows) == 1          # nothing new opened
    assert reqs.sent == []              # nothing sent


# ── Times, and refusing to guess them ────────────────────────────────────────

def test_no_recorded_working_week_asks_instead_of_offering(monkeypatch):
    """The rule inherited from hiring: recorded, or not at all."""
    agent, reqs = _agent(monkeypatch, avail=_Avail(
        error={"error": "no working hours are recorded",
               "code": "SCHEDULING_NOT_CONFIGURED"}))
    out, _ = agent._propose_meeting({"contact_email": "s@acme.com", "purpose": "coffee"})

    assert out["needs_working_hours"] is True
    assert "Ask for their working days" in out["instruction"]
    assert reqs.rows == [] and reqs.sent == []


def test_times_the_founder_named_are_still_checked(monkeypatch):
    """'Tuesday at four' said out loud is not a claim the diary is free."""
    agent, reqs = _agent(monkeypatch, avail=_Avail(busy=[BASE.isoformat()]))
    out, _ = agent._propose_meeting({
        "contact_email": "s@acme.com", "purpose": "coffee",
        "slots": [BASE.isoformat()]})

    assert "already booked" in out["error"]
    assert reqs.rows == []


def test_times_the_founder_named_are_used_rather_than_re_derived(monkeypatch):
    named = (BASE + timedelta(days=1)).isoformat()
    agent, reqs = _agent(monkeypatch, avail=_Avail(slots=["ignored"]))
    out, _ = agent._propose_meeting({
        "contact_email": "s@acme.com", "purpose": "coffee", "slots": [named]})

    assert out["offered"] == [named]


# ── The row comes before the send ────────────────────────────────────────────

def test_the_row_exists_before_anything_is_sent(monkeypatch):
    agent, reqs = _agent(monkeypatch, send="sent",
                         avail=_Avail(slots=[BASE.isoformat()]))
    out, action = agent._propose_meeting({"contact_email": "s@acme.com",
                                          "contact_name": "Sarah",
                                          "purpose": "coffee"})

    assert len(reqs.rows) == 1
    assert reqs.sent == [out["request_id"]]
    assert action["request_id"] == out["request_id"]
    assert "SENT" in out["instruction"]


def test_waiting_on_approval_is_not_reported_as_done(monkeypatch):
    """The email is in an approval queue - nobody has been offered anything yet."""
    agent, reqs = _agent(monkeypatch, send="draft",
                         avail=_Avail(slots=[BASE.isoformat()]))
    out, _ = agent._propose_meeting({"contact_email": "s@acme.com", "purpose": "coffee"})

    assert reqs.sent == []                       # still pending_send
    assert "WAITING ON THEM" in out["instruction"]


def test_a_send_that_failed_closes_the_row_it_opened(monkeypatch):
    """Otherwise the row sits as an offer nobody received, and the matcher hunts for
    answers to a question never asked."""
    agent, reqs = _agent(monkeypatch, send="error",
                         avail=_Avail(slots=[BASE.isoformat()]))
    out, action = agent._propose_meeting({"contact_email": "s@acme.com",
                                          "purpose": "coffee"})

    assert action["type"] == "error"
    assert len(reqs.handed_back) == 1
    assert "could not be sent" in reqs.handed_back[0][1]


def test_a_row_that_could_not_be_opened_sends_nothing(monkeypatch):
    agent, reqs = _agent(monkeypatch, requests=_Requests(refuse_open=True),
                         avail=_Avail(slots=[BASE.isoformat()]))
    out, _ = agent._propose_meeting({"contact_email": "s@acme.com", "purpose": "coffee"})

    assert "nothing has been sent" in out["error"]
    assert reqs.sent == []


# ── Saying what we could not see ─────────────────────────────────────────────

def test_an_unreadable_diary_is_said_out_loud(monkeypatch):
    agent, _ = _agent(monkeypatch, send="sent",
                      avail=_Avail(slots=[BASE.isoformat()], partial=True))
    out, _ = agent._propose_meeting({"contact_email": "s@acme.com", "purpose": "coffee"})

    assert out["calendar_checked"] is False
    assert "could not be read" in out["instruction"]


def test_a_readable_diary_adds_no_caveat(monkeypatch):
    agent, _ = _agent(monkeypatch, send="sent", avail=_Avail(slots=[BASE.isoformat()]))
    out, _ = agent._propose_meeting({"contact_email": "s@acme.com", "purpose": "coffee"})

    assert out["calendar_checked"] is True
    assert "could not be read" not in out["instruction"]


# ── The email itself ─────────────────────────────────────────────────────────

def test_the_email_states_the_zone_it_is_talking_in():
    """'Tuesday at 4' between two cities is two meetings, and one person sits alone."""
    subject, body = CeoAgent._meeting_invite_text(
        "Sarah Chen", "coffee", [BASE.isoformat()], "Asia/Kolkata", 30)

    assert "All times Asia/Kolkata" in body
    assert "3:30 PM" in body            # 10:00 UTC in IST
    assert body.startswith("Hi Sarah,")
    assert subject == "Coffee?"


def test_an_unresolvable_zone_falls_back_to_utc_and_says_utc():
    _, body = CeoAgent._meeting_invite_text(None, "a call", [BASE.isoformat()],
                                            "Not/AZone", 45)

    assert "All times UTC" in body
    assert "10:00 AM" in body
    assert body.startswith("Hi,")


# ── The scoped autosend gate ─────────────────────────────────────────────────
#
# What this buys is the difference between arranging a meeting and asking permission to
# arrange one. What it must NOT buy is a standing yes on every email Alex ever writes -
# which is exactly what setting `gmail-send-email` to Allow would have bought.

from app.utils.action_permissions import is_scheduling_autosend


def test_the_gate_is_off_unless_the_founder_turned_it_on():
    assert is_scheduling_autosend(None) is False
    assert is_scheduling_autosend({}) is False
    assert is_scheduling_autosend({"config": {}}) is False
    assert is_scheduling_autosend({"config": {"scheduling_autosend": False}}) is False
    assert is_scheduling_autosend({"config": {"scheduling_autosend": True}}) is True


class _Accounts:
    """The gmail accounts connected for a workspace, primary first."""

    def __init__(self, *rows):
        self.rows = list(rows)

    def get_accounts(self, company_id, provider):
        return list(self.rows)


def _account(address, **config):
    return {"account_ref": address, "status": "connected", "is_primary": True,
            "config": {"primary_address": address, **config}}


def _gated(monkeypatch, *, config):
    """A CeoAgent whose one gmail account carries `config`."""
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co1"
    agent._integrations = _Accounts(
        {"account_ref": "a@x.com", "status": "connected", "is_primary": True,
         "config": {"primary_address": "a@x.com", **config}})
    return agent


def test_the_gate_reads_the_workspace_setting(monkeypatch):
    assert _gated(monkeypatch, config={"scheduling_autosend": True})._scheduling_autosend()
    assert not _gated(monkeypatch, config={})._scheduling_autosend()


def test_never_beats_the_exemption(monkeypatch):
    """An action switched off is the founder saying no to the whole category."""
    agent = _gated(monkeypatch, config={
        "scheduling_autosend": True,
        "action_permissions": {"gmail-send-email": "remove"}})

    assert agent._scheduling_autosend() is False


def test_no_gmail_connected_means_no_automatic_send():
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id, agent._integrations = "co1", _Accounts()

    assert agent._scheduling_autosend() is False
    assert agent._scheduling_sender()["account_ref"] is None


def test_an_unreadable_integration_refuses_rather_than_defaults_open():
    """An error is not a founder saying yes."""
    class Boom:
        def get_accounts(self, *a, **k):
            raise RuntimeError("db down")

    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id, agent._integrations = "co1", Boom()

    assert agent._scheduling_autosend() is False


# ── Which mailbox it comes from ──────────────────────────────────────────────
#
# A workspace can have a personal Gmail and a work one. Until the sender was settled the
# send resolved to whichever came back first - which happened to be right, and that is
# worse than wrong: nothing was choosing and nothing was saying so.

def test_the_account_carrying_the_permission_is_the_one_that_sends():
    """One switch names both the permission and the mailbox that holds it."""
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co1"
    agent._integrations = _Accounts(
        _account("work@co.com"),
        {**_account("me@gmail.com", scheduling_autosend=True), "is_primary": False})

    sender = agent._scheduling_sender()
    assert sender["account_ref"] == "me@gmail.com"
    assert sender["autosend"] is True


def test_with_no_permission_anywhere_it_names_the_primary_and_still_asks():
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co1"
    agent._integrations = _Accounts(_account("work@co.com"), _account("me@gmail.com"))

    sender = agent._scheduling_sender()
    assert sender["account_ref"] == "work@co.com"      # primary first
    assert sender["autosend"] is False


def test_a_blocked_account_is_not_a_candidate_at_all():
    """Never on the action beats a narrower yes on scheduling."""
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co1"
    agent._integrations = _Accounts(
        _account("me@gmail.com", scheduling_autosend=True,
                 action_permissions={"gmail-send-email": "remove"}))

    assert agent._scheduling_sender()["account_ref"] is None


def test_the_founder_is_told_which_address_wrote(monkeypatch):
    agent, reqs = _agent(monkeypatch, send="sent", avail=_Avail(slots=[BASE.isoformat()]))
    agent._scheduling_sender = lambda: {"account_ref": "me@gmail.com",
                                        "address": "me@gmail.com", "autosend": False}
    out, _ = agent._propose_meeting({"contact_email": "s@acme.com", "purpose": "coffee"})

    assert out["from"] == "me@gmail.com"
    assert "WHICH OF THEIR ADDRESSES" in out["instruction"]


def test_the_gate_on_sends_without_asking(monkeypatch):
    agent, reqs = _agent(monkeypatch, avail=_Avail(slots=[BASE.isoformat()]))
    agent._scheduling_sender = lambda: {"account_ref": "me@gmail.com",
                                        "address": "me@gmail.com", "autosend": True}
    fired = []
    agent._auto_send_result = lambda *a, **kw: (
        fired.append(kw.get("why")) or ({"sent": True}, {"type": "tool_action_sent"}))
    agent._prepare_tool_action = lambda a: (_ for _ in ()).throw(
        AssertionError("went through the generic approval path"))

    out, _ = agent._propose_meeting({"contact_email": "s@acme.com", "purpose": "coffee"})

    assert reqs.sent == [out["request_id"]]
    assert "without asking" in fired[0]
    assert "SENT" in out["instruction"]


def test_an_explicit_send_instruction_is_the_confirmation(monkeypatch):
    agent, reqs = _agent(monkeypatch, avail=_Avail(slots=[BASE.isoformat()]))
    agent._turn_message = "Send the coffee meeting options to s@acme.com now"
    agent._scheduling_sender = lambda: {
        "account_ref": "me@gmail.com", "address": "me@gmail.com", "autosend": False,
    }
    fired = []
    agent._auto_send_result = lambda *a, **kw: (
        fired.append(kw.get("why")) or ({"sent": True}, {"type": "tool_action_sent"}))
    agent._prepare_tool_action = lambda a: (_ for _ in ()).throw(
        AssertionError("explicit send was incorrectly sent back for another confirmation"))

    out, _ = agent._propose_meeting({"contact_email": "s@acme.com", "purpose": "coffee"})

    assert reqs.sent == [out["request_id"]]
    assert "explicitly authorised" in fired[0]


def test_do_not_send_is_not_confirmation(monkeypatch):
    agent, reqs = _agent(monkeypatch, send="draft", avail=_Avail(slots=[BASE.isoformat()]))
    agent._turn_message = "Draft the options but do not send them"
    agent._scheduling_sender = lambda: {
        "account_ref": "me@gmail.com", "address": "me@gmail.com", "autosend": False,
    }
    agent._auto_send_result = lambda *a, **kw: (_ for _ in ()).throw(
        AssertionError("a negative instruction must never send"))

    _, action = agent._propose_meeting({"contact_email": "s@acme.com", "purpose": "coffee"})

    assert action["type"] == "tool_action_draft"
    assert reqs.sent == []


def test_generic_time_options_email_is_upgraded_to_stateful_scheduling():
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co1"
    agent.documents_enabled = True
    agent._turn_message = (
        "Send the coffee meeting time options to s@acme.com now"
    )
    seen = []
    agent._propose_meeting = lambda args: (
        seen.append(args) or ({"sent": True}, {"type": "meeting_proposed"}))
    agent._prepare_tool_action = lambda args: (_ for _ in ()).throw(
        AssertionError("meeting options must not become an untracked generic email"))

    _, action = agent._dispatch_tool("prepare_tool_action", {
        "provider": "gmail",
        "action_name": "gmail-send-email",
        "action_label": "Coffee options",
        "props": {"to": "s@acme.com", "subject": "Coffee?", "body": "Some times"},
    })

    assert action["type"] == "meeting_proposed"
    assert seen == [{"contact_email": "s@acme.com", "purpose": "coffee",
                     "duration_minutes": 30}]


def test_an_ordinary_email_about_a_meeting_stays_correspondence():
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co1"
    agent.documents_enabled = True
    agent._turn_message = "Email s@acme.com the agenda from yesterday's meeting"
    expected = ({"draft": True}, {"type": "tool_action_draft"})
    agent._prepare_tool_action = lambda args: expected
    agent._propose_meeting = lambda args: (_ for _ in ()).throw(
        AssertionError("an agenda email is not a scheduling request"))

    assert agent._dispatch_tool("prepare_tool_action", {
        "provider": "gmail", "action_name": "gmail-send-email",
        "props": {"to": "s@acme.com", "body": "Agenda"},
    }) == expected


def test_a_model_cannot_change_the_founders_explicit_meeting_recipient():
    agent = CeoAgent.__new__(CeoAgent)
    agent._turn_message = "Schedule coffee with right@acme.com"

    out = agent._meeting_proposal_from_email_action({
        "action_name": "gmail-send-email",
        "props": {"to": "wrong@acme.com"},
    })

    assert out["contact_email"] == "right@acme.com"
