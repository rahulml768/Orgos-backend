"""A teammate invited to one department talks to that department and nothing else.

Covers the checks behind it: which threads they may use, which threads they are listed,
the standup they may ask for, how the employee addresses them, and the hop an agent could
otherwise make into another department on their behalf.
"""
from types import SimpleNamespace

import pytest

from app.api.v1 import chat_controller, employee_controller
from app.core.exceptions import ForbiddenException
from app.repositories.chat_repository import ChatSessionRepository
from app.services.employee_chat_service import EmployeeChatService

MARKETING, SALES = "dept-mkt", "dept-sales"

SCOPED = {
    "role": "manager",
    "permissions": ["departments.view", "chat.employees", "approvals.review_department"],
    "department_ids": [MARKETING],
    "departments": [{"id": MARKETING, "name": "Marketing", "authority_type": "head"}],
    "is_department_authority": True,
    "is_full_access": False,
    "user_id": "u-mkt",
}
OWNER = {**SCOPED, "role": "owner", "permissions": [], "department_ids": [], "is_full_access": True}

THREADS = {
    "alex-thread": {"id": "alex-thread", "employee_id": None, "session_kind": "alex"},
    "taylor-thread": {"id": "taylor-thread", "employee_id": "taylor", "session_kind": "employee"},
    "dana-thread": {"id": "dana-thread", "employee_id": "dana", "session_kind": "employee"},
}
EMPLOYEE_DEPT = {"taylor": MARKETING, "dana": SALES}


def _employee_chat():
    """The real department check, over a fake roster instead of the database."""
    svc = EmployeeChatService.__new__(EmployeeChatService)
    svc._assert_employee = lambda company_id, employee_id: {
        "id": employee_id, "department_id": EMPLOYEE_DEPT[employee_id],
    }
    return svc


@pytest.fixture
def fake_container(monkeypatch):
    calls = {}

    def get_sessions(company_id, *, limit=20, offset=0, department_ids=None):
        calls["department_ids"] = department_ids
        return {"sessions": [], "total": 0, "has_more": False}

    chat = SimpleNamespace(
        session_row=lambda session_id, company_id: THREADS.get(session_id),
        get_sessions=get_sessions,
    )
    monkeypatch.setattr(chat_controller, "container",
                        SimpleNamespace(chat=chat, employee_chat=_employee_chat()))
    return calls


@pytest.mark.parametrize("session_id", [None, "alex-thread", "not-this-company"])
def test_a_scoped_teammate_cannot_reach_alex(fake_container, session_id):
    # No thread, or one the company does not own, is answered by opening a thread with
    # Alex - so all three are Alex.
    with pytest.raises(ForbiddenException, match="chat.alex"):
        chat_controller._guard_thread(SCOPED, "co", session_id)


def test_a_scoped_teammate_can_use_their_own_departments_thread(fake_container):
    chat_controller._guard_thread(SCOPED, "co", "taylor-thread")


def test_a_scoped_teammate_cannot_use_another_departments_thread(fake_container):
    with pytest.raises(ForbiddenException, match="your department"):
        chat_controller._guard_thread(SCOPED, "co", "dana-thread")


@pytest.mark.parametrize("session_id", [None, "alex-thread", "taylor-thread", "dana-thread"])
def test_the_owner_can_use_every_thread(fake_container, session_id):
    chat_controller._guard_thread(OWNER, "co", session_id)


def test_a_scoped_teammate_is_listed_only_their_departments_threads(fake_container):
    auth = {"session": {"active_company_id": "co"}}
    chat_controller.list_sessions(limit=20, offset=0, auth=auth, rbac=SCOPED)
    assert fake_container["department_ids"] == [MARKETING]
    chat_controller.list_sessions(limit=20, offset=0, auth=auth, rbac=OWNER)
    assert fake_container["department_ids"] is None


def test_an_empty_scope_lists_nothing_without_asking_the_database():
    repo = ChatSessionRepository.__new__(ChatSessionRepository)
    repo._db = None   # any query would fail on this
    assert repo.get_by_company("co", department_ids=[]) == ([], 0)


@pytest.mark.parametrize("department_id", [None, SALES])
def test_a_scoped_teammate_gets_only_their_own_standup(department_id):
    resp = employee_controller.team_standup(
        SimpleNamespace(department_id=department_id),
        auth={"session": {"active_company_id": "co"}}, rbac=SCOPED,
    )
    assert resp.status_code == 403


def test_the_employee_knows_a_teammate_is_not_the_founder():
    svc = EmployeeChatService.__new__(EmployeeChatService)
    requester = {"name": "Priya Shah", "department_ids": [MARKETING],
                 "departments": ["Marketing"], "approver": False}
    history = [
        {"role": "user", "content": "ship the launch post", "metadata": {}},
        {"role": "user", "content": "add the pricing link", "metadata": {"sent_by": "Priya Shah"}},
    ]
    ctx = svc._build_chat_context(history, None, {"name": "Taylor", "role": "marketing_director"},
                                  "casual", None, "", requester=requester)
    assert "Priya Shah" in ctx and "not the founder" in ctx
    assert "Marketing" in ctx
    # A shared thread says who sent each message.
    assert "Founder: ship the launch post" in ctx
    assert "Priya Shah: add the pricing link" in ctx

    founder_ctx = svc._build_chat_context([], None, {"name": "Taylor", "role": "marketing_director"},
                                          "casual", None, "")
    assert "The founder is speaking with you" in founder_ctx


def _agent_in_marketing(human_departments):
    from app.agents.base import EmployeeAgent
    agent = EmployeeAgent.__new__(EmployeeAgent)
    agent.company_id = "co"
    agent.node = {"id": "taylor", "name": "Taylor", "role": "marketing_director",
                  "department_id": MARKETING}
    agent._human_departments = human_departments
    agent._orch_emit = None
    return agent


def test_an_agent_working_for_a_scoped_teammate_cannot_consult_another_department(monkeypatch):
    from app.repositories import department_repository
    monkeypatch.setattr(department_repository.DepartmentRepository, "__init__", lambda self: None)
    monkeypatch.setattr(department_repository.DepartmentRepository, "get_by_company",
                        lambda self, company_id: [{"id": MARKETING, "name": "Marketing"},
                                                  {"id": SALES, "name": "Sales"}])
    out, event = _agent_in_marketing([MARKETING])._consult_department(
        {"department": "Sales", "question": "Which leads came in this week?"})
    assert "cannot direct Sales" in out["error"]
    assert event["type"] == "error"
