from types import SimpleNamespace

import pytest

from app.agents.reply_constraints import reply_word_limit


@pytest.mark.parametrize("prompt, expected", [
    ("Maximum 65 words, draft only.", 65),
    ("Write a 35-word-or-shorter welcome message.", 35),
    ("Ab 35 words ke andar karo.", 35),
    ("No more than 75 words.", 75),
    ("Each draft at most 65 words.", None),
    ("Write a 600 word article.", None),
    ("Under 60 words, ideally within 40 words.", 40),
    ("ONE paragraph of 180 to 220 words.", 220),
    ("One paragraph of 40–60 words.", 60),
])
def test_only_explicit_whole_reply_upper_bounds(prompt, expected):
    assert reply_word_limit(prompt) == expected


def test_overlong_reply_is_revised_before_delivery(monkeypatch):
    from app.agents.ceo.agent import CeoAgent
    calls = []

    def respond(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Welcome! Join us."))])

    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", respond)
    alex = object.__new__(CeoAgent)
    draft = "Welcome to our friendly community, please join us today."
    assert alex._fit_reply_word_limit(draft, 4, "At most 4 words. End: Join us.") == "Welcome! Join us."
    assert "End: Join us." in calls[0]["messages"][-1]["content"]
    assert alex._fit_reply_word_limit("Join us.", 4, "At most 4 words.") == "Join us."
    assert len(calls) == 1


def test_underlength_paragraph_is_expanded_within_range(monkeypatch):
    from app.agents.ceo.agent import CeoAgent

    revised = "Send a photo first. We inspect the chair before preparing a written estimate."
    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", lambda **kwargs:
                        SimpleNamespace(choices=[SimpleNamespace(
                            message=SimpleNamespace(content=revised))]))
    alex = object.__new__(CeoAgent)
    assert alex._fit_reply_word_limit("Send a photo.", 15,
                                     "One paragraph of 10 to 15 words.") == revised
