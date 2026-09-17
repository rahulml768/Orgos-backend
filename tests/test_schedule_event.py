"""Arranging a meeting leaves it on nobody's calendar.

The founder asks Alex to email a partner about tomorrow's meeting. The email goes. And
that is where it ends - the meeting now exists in the world, agreed with a real person at a
real time, and the only record of it is a sent message. Nobody asked for the calendar entry
because everybody was thinking about the email.

Two things had to be true for Alex to close that loop, and neither was:

  He had no way to put anything on a calendar. `calendar_connection` reads status and syncs;
  nothing created an event. Prompting him to offer would have been a promise he could not keep.

  The obvious workaround was worse. Google Calendar connects through our OWN OAuth and
  writes an `integrations` row that looks connected to everything reading that table - so
  routing it through the tools layer hands Pipedream or Composio an account id neither has
  ever seen, and the founder gets "account not found" for a calendar they can watch working.
"""

import pytest

from datetime import datetime, timedelta, timezone

from app.agents.ceo.agent import TOOLS, CeoAgent, build_system_prompt
from app.integrations import registry

#: Relative, not written down. A hardcoded date is a test that passes until the day it
#: quietly starts testing something else: this one aged past, so every call began hitting
#: the "that time has already gone" guard instead of the branch it was written for.
FUTURE = (datetime.now(timezone.utc) + timedelta(days=7)).replace(
    hour=9, minute=30, second=0, microsecond=0).isoformat()


def _tool(name):
    return next(t["function"] for t in TOOLS if t["function"]["name"] == name)


# ── A connection we own is not a backend's to run ────────────────────────────

def test_a_natively_connected_provider_is_recognised():
    """The row says so itself - `config.auth_mode` - so this is read, not guessed."""
    assert registry.is_native({"config": {"auth_mode": "direct_oauth"}}) is True
    assert registry.is_native({"config": {"integrations_backend": "composio"}}) is False
    assert registry.is_native({"config": {}}) is False
    assert registry.is_native(None) is False


def test_a_native_connection_is_refused_by_the_tools_layer():
    """Better a true sentence than "account not found" for a working calendar."""
    import inspect
    from app.services.integrations.integration_action_service import IntegrationActionService
    src = inspect.getsource(IntegrationActionService.execute)

    assert "registry.is_native" in src
    assert "connected directly" in src


# ── The tool itself ──────────────────────────────────────────────────────────

def test_alex_can_actually_put_something_on_the_calendar():
    assert _tool("calendar")
    assert hasattr(CeoAgent, "_schedule_event")


def test_it_needs_a_real_time_and_says_so():
    spec = _tool("calendar")
    assert "kind" in spec["parameters"]["required"]
    assert "title" in spec["parameters"]["properties"]
    assert "starts_at" in spec["parameters"]["properties"]
    assert "never invent one" in spec["description"]


def test_inviting_attendees_is_flagged_as_messaging_real_people():
    """An event with attendees sends invites. That is a second outward message, not a
    detail of the first one, and it must not ride along silently."""
    desc = _tool("calendar")["description"]
    assert "sends those addresses" in desc
    assert "unless the founder asked" in desc


def test_a_missing_title_or_time_is_refused(monkeypatch):
    agent = CeoAgent.__new__(CeoAgent)
    for args in ({"title": "Sync"}, {"starts_at": FUTURE}, {}):
        result, _ = agent._schedule_event(args)
        assert "error" in result


def test_a_disconnected_calendar_is_a_fixable_state_not_a_failure(monkeypatch):
    """NOT_CONNECTED is one click away from working, so it comes back labelled as such
    rather than as an apology."""
    # A connection can disappear after the availability check and before the write.
    monkeypatch.setattr("app.services.scheduling.availability_service.AvailabilityService.check_window",
                        lambda *a, **k: {"available": True, "calendar_checked": True})
    class _Svc:
        async def create_meeting(self, *a, **kw):
            return {"error": "Google Calendar is not connected", "code": "NOT_CONNECTED"}

    monkeypatch.setattr(
        "app.services.scheduling.google_calendar_sync_service.GoogleCalendarSyncService", _Svc)
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "c1"

    result, _ = agent._schedule_event(
        {"title": "Pricing call", "starts_at": FUTURE})
    assert result["success"] is False
    assert result["needs_connect"] is True


def test_the_unsupervised_pass_cannot_book_meetings():
    """The proactive review runs with nobody watching. Putting a meeting on the founder's
    calendar - and possibly inviting people to it - is not a read-only act."""
    from app.services.company.proactive_service import SAFE_TOOLS
    assert "schedule_event" not in SAFE_TOOLS


# ── The guidance is a principle, not a trigger word ──────────────────────────

def test_noticing_the_second_step_is_judgement_not_pattern_matching():
    """A rule like "if the message says meeting, offer a calendar entry" is exactly the
    static matching this codebase keeps rejecting - it fires on the word and misses the
    case, forever."""
    prompt = build_system_prompt(company={"name": "OurCo"}, connected_integrations=[],
                                 departments=[])

    assert "ARRANGING SOMETHING LEAVES A SECOND THING UNDONE" in prompt
    assert "not a rule to match on words" in prompt
    assert "do not scan for" in prompt


def test_the_offer_is_grounded_and_the_second_message_is_confirmed():
    prompt = build_system_prompt(company={"name": "OurCo"}, connected_integrations=[],
                                 departments=[])
    # Grounded: it comes from what happened, not from a habit of suggesting extras.
    assert "not from a general habit of suggesting extras" in prompt
    # And anything reaching other people is offered, never assumed.
    assert "SECOND message to real people" in prompt


def test_a_missing_integration_does_not_kill_the_offer():
    """"Not connected" is a fact to state, not a reason to stay quiet about the gap the
    founder now has."""
    prompt = build_system_prompt(company={"name": "OurCo"}, connected_integrations=[],
                                 departments=[])
    assert "does not change the offer" in prompt
