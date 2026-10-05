"""What a company with nothing connected can actually do.

27 of this department's tools need no integration at all, and nobody could discover that. A
new company would run find_contacts, get a refusal, and conclude the whole thing needs
setting up before it does anything.
"""

import inspect

from app.agents.sales.director import SalesDirector


def _director(connected=()):
    d = SalesDirector.__new__(SalesDirector)
    d.company_id = "test-co"
    d._publish_table = lambda *a, **k: None
    d.provider_connected = lambda p: p in connected
    return d


def test_a_company_with_nothing_connected_still_has_most_of_the_team():
    res, _ = _director()._sales_readiness({})
    assert res["working_now"] >= 25
    # Finding people no longer waits on a paid finder: with none connected it reads each
    # company's own site (public_contacts). Only sending at volume is still blocked.
    assert set(res["blocked"]) == {"launch_campaign", "add_to_outreach_campaign"}
    assert res["connected"] == []


def test_the_count_is_asked_of_the_department_not_written_down():
    """A number typed into a docstring drifts the moment a tool is added or removed, and this
    one is the first thing a new company is told."""
    src = inspect.getsource(SalesDirector._department_tool_count)
    assert "_extra_tools" in src
    assert not any(ch.isdigit() for ch in
                   inspect.getsource(SalesDirector._sales_readiness).split("working =")[1]
                   .split("\n")[0])


def test_connecting_a_finder_does_not_unblock_sending():
    """Hunter turns a name into a verified address; it is not a sender, and a founder told
    it unlocked campaigns would connect it and find nothing changed."""
    res, _ = _director(connected=("hunter",))._sales_readiness({})
    assert "find_contacts" not in res["blocked"]
    assert "launch_campaign" in res["blocked"]      # still needs a sender


def test_one_sender_is_enough_however_it_is_spelt():
    """Instantly, Lemlist, Reply.io and Apollo all do the same job here."""
    for provider in ("instantly", "lemlist", "reply_io", "apollo"):
        res, _ = _director(connected=(provider,))._sales_readiness({})
        assert "launch_campaign" not in res["blocked"], provider


def test_the_cheapest_unlock_is_named_first():
    """Ordered by what it unlocks per unit of effort, not alphabetically or by price."""
    res, _ = _director()._sales_readiness({})
    names = [m["name"] for m in res["would_unlock"]]
    assert names[0] == "Gmail"
    assert "free" in res["would_unlock"][0]["cost"]


def test_it_is_not_presented_as_a_checklist_to_finish_first():
    """The team is useful today. A setup list implies it is not."""
    src = inspect.getsource(SalesDirector._sales_readiness)
    joined = src.replace('"\n                      "', "").replace('"\n                "', "")
    assert "Lead with what already works" in joined
    assert "not present this as a setup checklist" in joined
    assert "useful today" in joined


def test_a_company_with_nothing_is_told_the_honest_limitation():
    """The founder presses send themselves until Gmail is connected - said in one line rather
    than discovered as a refusal three tools later."""
    res, _ = _director()._sales_readiness({})
    assert "presses send themselves" in res["instruction"]

    res2, _ = _director(connected=("gmail",))._sales_readiness({})
    assert "presses send themselves" not in res2["instruction"]


def test_real_director_exports_readiness_without_a_content_mixin(monkeypatch):
    from unittest.mock import MagicMock
    from app.services.analytics import research_deliverable_service
    exporter = MagicMock()
    exporter.write_table.return_value = {"id": "readiness-artifact"}
    monkeypatch.setattr(research_deliverable_service, "ResearchDeliverableService", lambda: exporter)
    director = _director(("gmail",))
    del director._publish_table
    director.node = {"department_id": "sales"}
    result, _ = director._sales_readiness({})
    assert result["success"] and director._artifacts == [{"id": "readiness-artifact"}]
    assert exporter.write_table.call_args.kwargs["department_id"] == "sales"


def test_readiness_still_returns_connection_facts_when_export_fails(monkeypatch):
    from app.services.analytics import research_deliverable_service
    def unavailable():
        raise RuntimeError("artifact storage unavailable")
    monkeypatch.setattr(research_deliverable_service, "ResearchDeliverableService", unavailable)
    director = _director(("gmail",))
    del director._publish_table
    director.node = {"department_id": "sales"}
    result, _ = director._sales_readiness({})
    assert result["success"] and result["connected"] == ["Gmail"]
