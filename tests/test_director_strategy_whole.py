"""A marketing strategy is written whole, never split between specialists."""

from app.agents.marketing.director import _STRATEGY_ASK, MarketingDirector


def test_strategy_asks_are_recognised():
    assert _STRATEGY_ASK.search("Create a full marketing strategy for Agentra: ICP, positioning")
    assert _STRATEGY_ASK.search("hamari go-to-market strategy bana do")
    assert not _STRATEGY_ASK.search("Write a LinkedIn post about our launch")


def test_decompose_sends_a_strategy_back_to_the_strategy_tool():
    d = MarketingDirector.__new__(MarketingDirector)
    d._tools_used = ["decompose_task"]
    result, action = d._decompose_task({"task": "Create a full marketing strategy for Agentra"})
    assert result.get("use") == "marketing_strategy" and action["type"] == "error"
