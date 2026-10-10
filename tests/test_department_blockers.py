from unittest.mock import MagicMock, patch

from app.services.departments.blockers import BLOCKER, raise_if_repeating
from app.services.departments.charters import SALES

COMPANY = {"id": "c1", "name": "Acme", "description": "We sell widgets."}
DEPT = {"id": "d1", "name": "Sales"}
DIRECTOR = {"name": "Dana", "role": "sales_director"}


def _run(outcome, why=None):
    play = {"why": why} if why else {}
    return {"outcome": outcome, "reason": "Finish researched prospects",
            "created_at": "2026-10-09T10:55:00+00:00",
            "payload": {"prospecting": {"play": play, "found": [{"company": "X"}]}}}


def _store(runs, open_requests=()):
    store = MagicMock()
    store.recent_of_kind.return_value = runs
    store.open_requests.return_value = list(open_requests)
    store.record.side_effect = lambda row: {**row, "id": "s1"}
    return store


def _check(store, answer=None):
    ask = MagicMock(return_value=answer or {})
    with patch("app.repositories.department_signal_repository.DepartmentSignalRepository",
               return_value=store), \
         patch("app.services.outreach.public_contacts._ask", ask):
        result = raise_if_repeating(COMPANY, DEPT, SALES, DIRECTOR, "SALES_PROSPECT_BACKLOG")
    return result, ask


def test_one_stuck_run_is_a_bad_day_not_a_wall():
    result, ask = _check(_store([_run("blocked", "No email on file"), _run("done")]))
    assert result is None and not ask.called


def test_runs_that_do_not_say_why_raise_nothing_and_ask_no_model():
    result, ask = _check(_store([_run("no_matches"), _run("no_matches"), _run("failed")]))
    assert result is None and not ask.called


def test_the_same_recorded_wall_twice_goes_to_the_founder_once():
    store = _store([_run("blocked", "No email on file for A"), _run("blocked", "No email on file for B")])
    result, ask = _check(store, {"same_wall": True, "wall": "no emails", "team_can_fix": False,
                                 "ask_founder": "Can we get a contact-data tool?"})
    assert result["kind"] == BLOCKER and result["decision"] == "escalate"
    assert result["reason"] == "Can we get a contact-data tool?"
    assert store.record.call_count == 1


def test_an_open_question_is_not_asked_again():
    store = _store([_run("blocked", "No email"), _run("blocked", "No email")],
                   open_requests=[{"department": "Sales", "kind": BLOCKER}])
    result, ask = _check(store)
    assert result is None and not ask.called and not store.record.called


def test_a_wall_the_team_can_get_past_is_not_the_founders():
    store = _store([_run("blocked", "No email"), _run("blocked", "No email")])
    result, _ = _check(store, {"same_wall": True, "wall": "x", "team_can_fix": True, "ask_founder": ""})
    assert result is None and not store.record.called


def test_an_account_on_our_own_competitor_list_is_a_competitor_without_reading_its_site():
    from app.services.outreach.prospect_identity import check_buyer_site, on_competitor_list
    rivals = ["Sintra AI", "HubSpot", "Relevance AI"]
    assert on_competitor_list("Sintra", "sintra.ai", rivals) == "Sintra AI"
    assert on_competitor_list("HubSpot", "hubspot.com", rivals) == "HubSpot"
    assert on_competitor_list("Relevance", "relevanceai.com", rivals) == "Relevance AI"
    assert on_competitor_list("GoKwik", "gokwik.co", rivals) is None
    ask = MagicMock()
    result = check_buyer_site("HubSpot", "hubspot.com", None, ask=ask, competitors=rivals)
    assert result["competitor"] and not result["confirmed"] and not ask.called
