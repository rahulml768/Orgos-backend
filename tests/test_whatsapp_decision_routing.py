"""Step 3: a tapped button actually deciding the approval.

Steps 1 and 2 send buttons and read the tap back. This is the half that acts, so it is the
half that has to be careful about WHO tapped.

THE AUTHORITY IS NOT SLACK'S. There, a click arrives from an authenticated member of a
workspace linked to one company, and the workspace is the boundary. Here the only fact is a
phone number, and our business number is shared by every company on the deployment - so the
person is the identity, exactly as the ordinary message path already treats them.

BUT THE COMPANY IS NOT INFERRED. A chat message does not say which workspace it is about,
which is why that path has five fallbacks. An approval names its own, so the question is
narrower and has a real answer: is this approval inside a company this person owns? The
lookup walks their companies rather than reading the company_id off the approval - the id
came off a button, and fetching by id alone would let anyone holding one decide it.
"""

from __future__ import annotations

import pytest

from app.messaging.gateway import MessagingGateway

GW = MessagingGateway()
PHONE = "919876543210"
APPROVAL = "a1b2c3"


@pytest.fixture
def wired(monkeypatch):
    """Owner lookup, company list, approval store, review call and outbound text."""
    state = {
        "owner": "user-1",
        "companies": {"user-1": [{"id": "co-1"}]},
        "approvals": {("co-1", APPROVAL): {"id": APPROVAL, "status": "pending",
                                           "title": "Reply to Rachel"}},
        "sent": [],
        "reviewed": [],
    }

    monkeypatch.setattr(MessagingGateway, "_owner_for_number",
                        staticmethod(lambda n: state["owner"]))

    class Companies:
        def get_by_owner(self, owner):
            return state["companies"].get(owner, [])

    class Approvals:
        def get_by_id(self, aid, cid):
            return state["approvals"].get((cid, aid))

    class Service:
        def review_approval(self, aid, cid, status, **kw):
            state["reviewed"].append((aid, cid, status, kw.get("feedback")))
            return {"execution_result": {"status": "sent"}}

    monkeypatch.setattr("app.repositories.company_repository.CompanyRepository",
                        lambda: Companies())
    monkeypatch.setattr("app.repositories.approval_repository.ApprovalRepository",
                        lambda: Approvals())
    monkeypatch.setattr("app.services.workflow.approval_service.ApprovalService",
                        lambda: Service())
    monkeypatch.setattr("app.messaging.adapters.whatsapp.send_text",
                        lambda to, msg, **kw: state["sent"].append((to, msg)) or {})
    return state


def tap(decision="approve", sender=PHONE, approval_id=APPROVAL):
    GW._process_whatsapp_decision({"decision": decision, "sender": sender,
                                   "approval_id": approval_id, "user_name": "Rahul"})


# ── The happy path ──────────────────────────────────────────────────────────────

def test_a_tap_decides_the_approval(wired):
    tap("approve")
    assert wired["reviewed"] == [(APPROVAL, "co-1", "approved", "via WhatsApp by Rahul")]


def test_reject_is_carried_through_as_rejected(wired):
    tap("reject")
    assert wired["reviewed"][0][2] == "rejected"


def test_the_outcome_comes_back_as_a_new_message(wired):
    """There is no card to rewrite - Meta cannot edit a sent message. Slack replaces the
    original in place; here the only way to close the loop is to say something."""
    tap("approve")
    to, msg = wired["sent"][-1]
    assert to == PHONE
    assert "Approved" in msg and "Reply to Rachel" in msg


def test_a_rejection_says_plainly_that_nothing_went_out(wired):
    """The founder's actual question after tapping Reject."""
    tap("reject")
    assert "Nothing was sent" in wired["sent"][-1][1]
    assert not any("Approved" in m for _, m in wired["sent"])


# ── Who is allowed to decide ────────────────────────────────────────────────────

def test_an_unknown_number_decides_nothing(wired, monkeypatch):
    """Whoever comes back gets to act on a company's mail. A number no profile claims is
    not a person we can attribute a decision to."""
    monkeypatch.setattr(MessagingGateway, "_owner_for_number", staticmethod(lambda n: None))
    tap()
    assert wired["reviewed"] == []
    assert "don't recognise this number" in wired["sent"][-1][1]


def test_an_approval_in_someone_elses_company_is_refused(wired):
    """The check that makes the button id safe to hold. Fetching the approval by id alone
    would let anyone who ever saw one decide it."""
    wired["approvals"] = {("co-OTHER", APPROVAL): {"id": APPROVAL, "status": "pending",
                                                   "title": "Not yours"}}
    tap()
    assert wired["reviewed"] == []
    assert "can't find that approval" in wired["sent"][-1][1]


def test_the_company_is_proved_by_lookup_not_read_off_the_button(wired):
    """Membership is established by asking each of their companies for the approval, so a
    forged or stale button cannot name its own company."""
    import inspect

    src = inspect.getsource(MessagingGateway._approval_for_owner)
    assert "get_by_owner" in src
    assert "get_by_id(approval_id, cid)" in src


def test_an_owner_with_several_companies_finds_the_right_one(wired):
    wired["companies"]["user-1"] = [{"id": "co-0"}, {"id": "co-1"}, {"id": "co-2"}]
    tap()
    assert wired["reviewed"][0][1] == "co-1"


# ── Tapping twice ───────────────────────────────────────────────────────────────

def test_an_already_decided_approval_is_not_run_again(wired):
    """A WhatsApp message keeps its buttons forever - there is no way to grey them out. The
    same card can be tapped by the same person wondering whether it worked, or by someone
    scrolling back a week later."""
    wired["approvals"][("co-1", APPROVAL)]["status"] = "approved"
    tap()
    assert wired["reviewed"] == []


def test_a_second_tap_says_what_already_happened(wired):
    """Silence would read as the button being broken, which is what makes someone tap it a
    third time."""
    wired["approvals"][("co-1", APPROVAL)]["status"] = "rejected"
    tap()
    assert "already rejected" in wired["sent"][-1][1]


# ── Failure ─────────────────────────────────────────────────────────────────────

def test_a_crash_still_answers_the_person(wired, monkeypatch):
    """A tap that produces nothing at all is indistinguishable from a dead integration, and
    the approval is still sitting there - so say where it is."""
    class Boom:
        def review_approval(self, *a, **kw):
            raise RuntimeError("db down")

    monkeypatch.setattr("app.services.workflow.approval_service.ApprovalService", lambda: Boom())
    tap()
    assert "Approvals" in wired["sent"][-1][1]


def test_nothing_is_decided_when_the_lookup_itself_fails(wired, monkeypatch):
    class Boom:
        def get_by_owner(self, owner):
            raise RuntimeError("db down")

    monkeypatch.setattr("app.repositories.company_repository.CompanyRepository",
                        lambda: Boom())
    tap()
    assert wired["reviewed"] == []
