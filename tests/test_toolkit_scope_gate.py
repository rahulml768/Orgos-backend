"""Opening a capability the task was not read as needing asks once before allowing it."""

from app.agents.base import EmployeeAgent


class _Agent(EmployeeAgent):
    """Only the pieces _open_toolkit touches."""

    def __init__(self, planned):
        self.node = {"role": "seo_specialist"}
        self._open_families = set(planned)
        self._planned_families = set(planned)

    def _capability_families(self):
        return {
            "AUDIT": ("the health of a site", ("site_audit", "technical_seo_audit")),
            "CONTENT": ("one piece of content", ("on_page_optimize", "content_refresh_scan")),
            "RESEARCH": ("demand and rivals", ("keyword_research",)),
        }


def test_first_request_for_out_of_scope_work_asks_instead_of_opening():
    """Asked to optimise a page's content, the agent opened AUDIT and published a full site
    audit beside the answer. A line in the tool description did not hold."""
    agent = _Agent({"CONTENT"})
    out, meta = agent._open_toolkit({"capability": "AUDIT"})

    assert out["opened"] is False
    assert meta["type"] == "toolkit_scope_query"
    assert "CONTENT" in out["scope"] and "AUDIT" in out["scope"]
    assert "site_audit" not in str(out)                  # the tools are not handed over
    assert "AUDIT" not in agent._open_families


def test_asking_again_opens_it():
    """A scoping call the agent disagrees with must never be what stops the real work."""
    agent = _Agent({"CONTENT"})
    agent._open_toolkit({"capability": "AUDIT"})
    out, meta = agent._open_toolkit({"capability": "AUDIT"})

    assert out["opened"] == "AUDIT"
    assert meta["type"] == "toolkit_opened"
    assert "site_audit" in out["tools_now_available"]
    assert "AUDIT" in agent._open_families


def test_a_family_the_task_was_scoped_to_opens_immediately():
    agent = _Agent({"CONTENT", "RESEARCH"})
    out, _ = agent._open_toolkit({"capability": "RESEARCH"})
    assert out["opened"] == "RESEARCH"


def test_each_capability_is_queried_at_most_once():
    """The gate is a question, not a toll - a second unrelated capability gets its own
    single question, and neither is asked twice."""
    agent = _Agent({"CONTENT"})
    assert agent._open_toolkit({"capability": "AUDIT"})[0]["opened"] is False
    assert agent._open_toolkit({"capability": "RESEARCH"})[0]["opened"] is False
    assert agent._open_toolkit({"capability": "AUDIT"})[0]["opened"] == "AUDIT"
    assert agent._open_toolkit({"capability": "RESEARCH"})[0]["opened"] == "RESEARCH"


def test_an_unknown_capability_still_errors():
    out, meta = _Agent({"CONTENT"})._open_toolkit({"capability": "NONSENSE"})
    assert "error" in out and meta["type"] == "error"
