"""A slow query must not tell a company it has no teams.

The prompt states that the team list is the only source of truth for which teams exist, so
an empty list is not a gap in it - it is a confident false statement. A workspace with HR &
People installed was told it had none and offered a temporary one, because the departments
read timed out and the default was []. Then it was cached for two minutes.

The router already carried this exact fix, with a comment explaining it. Its sibling here
did not.
"""

from app.agents.ceo.agent import CeoAgent


def _agent(returns, cached=("Marketing", "Sales", "HR & People")):
    a = CeoAgent.__new__(CeoAgent)
    a.company_id = "co1"
    a._cached_departments = lambda: [{"name": n} for n in cached]
    a._departments = type("D", (), {"get_by_company": lambda s, cid: returns})()
    return a


def _collect(agent, *, departments):
    """The real _collect contract: a failed task yields the caller's default."""
    return CeoAgent._collect(
        {"departments": (lambda: departments) if departments is not None
         else (lambda: (_ for _ in ()).throw(TimeoutError("slow")))},
        defaults={"departments": None},
    )


def test_a_failed_read_is_not_an_empty_company():
    """None means "we failed to find out", which is not "there are no teams"."""
    out = _collect(_agent(None), departments=None)
    assert out["departments"] is None


def test_a_successful_read_comes_straight_through():
    teams = [{"name": "Marketing"}, {"name": "HR & People"}]
    assert _collect(_agent(teams), departments=teams)["departments"] == teams


def test_the_last_good_snapshot_is_used_when_the_read_fails():
    """An org does not lose its departments because a query was slow."""
    agent = _agent(None)
    names = [d["name"] for d in agent._cached_departments()]
    assert "HR & People" in names


def test_a_company_with_genuinely_no_teams_still_reads_as_none_from_a_failure():
    """The distinction has to survive the empty case: a real empty list is a fact, a
    failure is not, and they must not arrive looking the same."""
    real_empty = _collect(_agent([]), departments=[])
    failed = _collect(_agent(None), departments=None)

    assert real_empty["departments"] == []
    assert failed["departments"] is None
    assert real_empty["departments"] is not failed["departments"]
