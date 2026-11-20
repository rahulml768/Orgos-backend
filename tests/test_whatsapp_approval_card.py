"""Step 4: the approval actually arriving on the founder's phone.

Steps 1-3 built the buttons, read the tap back, and decided the approval. None of it did
anything, because nothing ever sent a card. This is that.

WhatsApp is not a fallback for Slack and is not wired as one. They reach different moments -
Slack is where a founder works, WhatsApp is where they are an hour later - and a workspace
with no Slack connection should not therefore have no notification at all. Both go out;
whichever button is tapped first decides it, and the second finds it already settled.
"""

from __future__ import annotations

import pytest

from app.services.social import whatsapp_service as wa_svc


@pytest.fixture
def wired(monkeypatch):
    state = {"phone": "919876543210", "configured": True, "sent": [],
             "result": {"messages": [{"id": "wamid.OK"}]}}

    monkeypatch.setattr("app.messaging.adapters.whatsapp.configured",
                        lambda: state["configured"])
    monkeypatch.setattr(wa_svc, "_owner_phone", lambda cid: state["phone"])

    def fake_send(to, body, buttons, **kw):
        state["sent"].append({"to": to, "body": body, "buttons": buttons})
        return state["result"]

    monkeypatch.setattr("app.messaging.adapters.whatsapp.send_buttons", fake_send)
    return state


def post(**kw):
    args = {"approval_id": "a1b2c3", "title": "Reply to Rachel: pricing",
            "risk": "high", "detail": "To: rachel@bettercup.com.au"}
    return wa_svc.post_approval_card("co-1", **{**args, **kw})


# ── What goes out ───────────────────────────────────────────────────────────────

def test_the_card_is_sent_to_the_owners_phone(wired):
    assert post() is True
    assert wired["sent"][0]["to"] == "919876543210"


def test_it_carries_three_decisions_with_edit_last(wired):
    """Meta allows three buttons. The third is Edit, not "Open in app": moving a date or cutting
    a line used to have to be spelled Reject. It sits last so Approve and Reject keep the
    positions a thumb already knows."""
    post()
    titles = [t for _, t in wired["sent"][0]["buttons"]]
    assert titles == ["Approve", "Reject", "Edit"]


def test_each_button_carries_the_approval_it_decides(wired):
    """There is no response_url here - the id is the entire context that survives a tap."""
    post()
    ids = [i for i, _ in wired["sent"][0]["buttons"]]
    assert ids == ["approve::a1b2c3", "reject::a1b2c3", "edit::a1b2c3"]


def test_the_title_leads_because_it_is_the_decision(wired):
    post()
    assert "Reply to Rachel: pricing" in wired["sent"][0]["body"]


def test_risk_is_named_only_when_it_is_high(wired):
    """A label on every message stops being information."""
    post(risk="high")
    assert "Risk: high" in wired["sent"][0]["body"]
    post(risk="low")
    assert "Risk" not in wired["sent"][1]["body"]


def test_the_body_leaves_room_for_the_buttons(wired):
    """Read on a phone with two buttons underneath. A wall of text pushes them off the
    screen, and the full detail is in the app anyway."""
    post(detail="x" * 5000)
    assert len(wired["sent"][0]["body"]) <= wa_svc.BODY_ROOM


# ── When it cannot go ───────────────────────────────────────────────────────────

def test_nothing_is_sent_when_whatsapp_is_not_configured(wired):
    wired["configured"] = False
    assert post() is False
    assert wired["sent"] == []


def test_nothing_is_sent_when_the_owner_has_no_number(wired):
    wired["phone"] = ""
    assert post() is False
    assert wired["sent"] == []


def test_a_rejection_by_meta_is_reported_as_a_failure_not_a_success(wired):
    """Outside the 24-hour window Meta refuses. Returning True there would record a
    notification the founder never saw."""
    wired["result"] = {"error": {"code": 131047, "message": "outside window"}}
    assert post() is False


@pytest.mark.parametrize("missing", [{"approval_id": ""}, {"title": ""}])
def test_an_incomplete_approval_is_not_sent(wired, missing):
    assert post(**missing) is False
    assert wired["sent"] == []


def test_it_never_raises(wired, monkeypatch):
    """An approval that failed to reach WhatsApp is still in the app and still in Slack.
    Taking down the request that created it would turn a missed notification into lost
    work."""
    monkeypatch.setattr("app.messaging.adapters.whatsapp.send_buttons",
                        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    assert post() is False


# ── Where it is called from ─────────────────────────────────────────────────────

def test_approvals_go_to_whatsapp_as_well_as_slack():
    """Independent of Slack, not a fallback for it: a workspace with no Slack connection
    should not therefore have no notification at all."""
    import inspect

    from app.services.workflow.approval_service import ApprovalService

    src = inspect.getsource(ApprovalService.request_approval)
    assert "whatsapp_service import post_approval_card" in src
    # Not nested inside the "Slack didn't post" branch.
    assert "if not posted" in src
    assert src.index("if not posted") < src.index("whatsapp_service")
    assert "wa_card(company_id" in src
