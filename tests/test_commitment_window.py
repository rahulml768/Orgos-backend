"""'All the action items from today' - and the question it is not.

Asked at the end of a day of meetings, an unfiltered list returns three weeks of open
items. It is not wrong exactly; it just answers a question nobody asked, and it reads as
though nothing was listening.

The distinction the tests defend is that there are TWO dates on a commitment and they are
not interchangeable: when it was captured, and when it is owed. "What came out of today"
and "what is due today" often have nothing in common.
"""

from app.agents.ceo_agent import CeoAgent, _HANDLER_TOOLS


class _Repo:
    """Records what the tool asked the database for."""

    def __init__(self):
        self.calls = []

    def get_by_status(self, company_id, status, limit=30, *, since=None, due_before=None):
        self.calls.append({"status": status, "since": since, "due_before": due_before})
        return [{"id": "c1", "description": "send the deck", "owner": "alex",
                 "due_date": None}]


def _agent():
    agent = CeoAgent.__new__(CeoAgent)
    agent.company_id = "co1"
    agent._commitments = _Repo()
    return agent, agent._commitments


def _tool():
    return next(t["function"] for t in _HANDLER_TOOLS
                if t["function"]["name"] == "get_commitments")


# ── The two dates ────────────────────────────────────────────────────────────

def test_nothing_asked_for_means_everything_outstanding():
    agent, repo = _agent()
    agent._get_commitments({})

    assert repo.calls == [{"status": "open", "since": None, "due_before": None}]


def test_from_today_filters_on_when_it_was_captured():
    agent, repo = _agent()
    agent._get_commitments({"since": "2026-08-17"})

    assert repo.calls[0]["since"] == "2026-08-17"
    assert repo.calls[0]["due_before"] is None


def test_due_today_is_a_different_filter():
    agent, repo = _agent()
    agent._get_commitments({"due_before": "2026-08-17"})

    assert repo.calls[0]["due_before"] == "2026-08-17"
    assert repo.calls[0]["since"] is None


def test_both_can_be_asked_at_once():
    agent, repo = _agent()
    agent._get_commitments({"since": "2026-08-10", "due_before": "2026-08-20"})

    assert repo.calls[0] == {"status": "open", "since": "2026-08-10",
                             "due_before": "2026-08-20"}


def test_status_still_works_alongside():
    agent, repo = _agent()
    agent._get_commitments({"status": "done", "since": "2026-08-17"})

    assert repo.calls[0]["status"] == "done"


# ── What Alex is told about the difference ───────────────────────────────────

def test_the_tool_spells_out_which_date_is_which():
    """A model given two date fields and no guidance picks whichever is nearer the top."""
    desc = _tool()["description"]

    assert "CAPTURED" in desc and "OWED" in desc
    assert "action items from today" in desc


def test_the_tool_says_undated_items_are_not_due():
    desc = _tool()["description"]
    assert "commitment nobody dated is not due" in desc


def test_both_dates_are_offered_to_the_model():
    props = _tool()["parameters"]["properties"]
    assert "since" in props and "due_before" in props
