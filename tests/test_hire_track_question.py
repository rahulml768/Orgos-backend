"""The kind of hire is asked, not inferred from the job title.

A live incident: "i need to hire content writer for my marketing team", with two lines of
greeting above it, came back as `track: human, quote: "content writer"`. Nobody had said
human. The job title had been read as the choice, and because those words really were in
the message, every downstream check for a genuine quote passed on it - so the fork question
was never asked and the whole hiring team started on a track the founder never picked.

The instruction against exactly that was already in the prompt. It held with no history and
broke with a greeting above it, because it was sharing a call with another question. These
hold the shape of the fix: the track is asked ALONE, only when there is a hire, and the trap
it falls into is named in that prompt.
"""

import pytest

from app.agents.intent_router import IntentRouter, RouteDecision


@pytest.fixture
def asked(monkeypatch):
    """Capture every prompt, answer each with whatever the test queued."""
    prompts: list[str] = []
    answers: list[dict] = []

    def fake(prompt, **kwargs):
        prompts.append(prompt)
        return answers.pop(0) if answers else {}

    monkeypatch.setattr(IntentRouter, "_llm_json", staticmethod(fake))
    return prompts, answers


def test_the_track_is_a_second_question_asked_on_its_own(asked):
    prompts, answers = asked
    answers.extend([{"is_hire": True}, {"track": "human", "quote": "human"}])

    out = IntentRouter()._read_hire_track("hire a human writer", [])

    assert out == {"is_hire": True, "track": "human", "quote": "human"}
    assert len(prompts) == 2, "the two questions must not share a call"
    assert "is_hire" in prompts[0] and "track" not in prompts[0]
    assert "track" in prompts[1]


def test_nothing_asks_about_a_track_when_there_is_no_hire(asked):
    prompts, answers = asked
    answers.append({"is_hire": False})

    assert IntentRouter()._read_hire_track("update the leave policy", []) == {"is_hire": False}
    assert len(prompts) == 1


def test_the_track_prompt_names_the_mistake_it_has_to_avoid(asked):
    """Not decoration: the wrong answer is never 'designer instead of engineer', it is the
    role being read as the kind - so that is the case the prompt has to rule out."""
    prompts, answers = asked
    answers.extend([{"is_hire": True}, {"track": None, "quote": ""}])

    IntentRouter()._read_hire_track("i need a content writer", [])
    track_prompt = prompts[1].lower()

    assert "job title is not an answer" in track_prompt
    assert "null" in track_prompt
    for kind in ("human", "native ai agent", "paid external agent"):
        assert kind in track_prompt


def test_a_short_reply_to_the_question_is_still_the_same_hire(asked):
    """Split naively, the first question sees a bare 'Native AI agent' and says it is not
    about hiring - which throws the answer away and asks the fork a second time."""
    prompts, answers = asked
    answers.extend([{"is_hire": True}, {"track": "agent", "quote": "Native AI agent"}])

    IntentRouter()._read_hire_track("Native AI agent", [
        {"role": "assistant", "content": "human, native AI agent, or paid external agent?"}])

    assert "one-word reply" in prompts[0]


# ── What the router does with the answer ─────────────────────────────────────

def _router_reading(monkeypatch, reading: dict) -> RouteDecision:
    router = IntentRouter()
    monkeypatch.setattr(router, "_read_hire_track", lambda message, history: reading)
    decision = RouteDecision(action="delegate", department="HR & People", source="llm",
                             reason="hire")
    return router._settle_hire_fork("i need to hire a content writer", [], decision,
                                    ["HR & People"])


def test_no_track_stated_stops_and_asks(monkeypatch):
    out = _router_reading(monkeypatch, {"is_hire": True, "track": None, "quote": ""})
    assert out.action == "ask_hire_track"
    # The team is still named: asking a question is not a reason to forget who it is about.
    assert out.department == "HR & People"


def test_a_track_with_no_words_behind_it_is_not_a_track(monkeypatch):
    """A track and an empty quote is the shape an inference arrives in."""
    out = _router_reading(monkeypatch, {"is_hire": True, "track": "human", "quote": ""})
    assert out.action == "ask_hire_track"


def test_a_stated_track_goes_straight_to_hr(monkeypatch):
    out = _router_reading(monkeypatch, {"is_hire": True, "track": "human", "quote": "human"})
    assert out.action == "delegate"
    assert out.department == "HR & People"
