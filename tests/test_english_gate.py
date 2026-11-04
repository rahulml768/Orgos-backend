"""An English-speaking founder is never shown a Devanagari reply: the opening of the streamed
reply is held back, and a reply that turns out to be Devanagari is translated before it is shown."""
import asyncio

from app.agents.ceo import agent as ceo


def _run(on, deltas, monkeypatch=None):
    gate = ceo._EnglishGate(on)
    shown = []
    for d in deltas:
        shown += gate.feed(d)
    held, english = asyncio.run(gate.end())
    return shown + held, english


def test_an_english_reply_streams_through_unchanged():
    deltas = ["On it - I'll get the ", "Marketing team on the first-week plan, and ", "the LinkedIn post, today."]
    out, english = _run(True, deltas)
    assert "".join(out) == "".join(deltas) and english is None


def test_a_gate_that_is_off_holds_nothing():
    out, english = _run(False, ["पहले ", "हफ़्ते"])
    assert out == ["पहले ", "हफ़्ते"] and english is None


def test_a_devanagari_reply_is_collected_and_sent_as_english(monkeypatch):
    monkeypatch.setattr(ceo, "_to_english", lambda text: "The team will do the first-week plan.")
    out, english = _run(True, ["पहले ", "हफ़्ते की योजना ", "में टीम यह करेगी"])
    assert english == "The team will do the first-week plan."
    assert "".join(out) == english


def test_a_failed_translation_falls_back_to_the_original_text(monkeypatch):
    def boom(**kw): raise RuntimeError("provider down")
    monkeypatch.setattr(ceo, "_llm_call_resilient", boom)
    assert ceo._to_english("नमस्ते टीम") == "नमस्ते टीम"


def test_a_short_english_reply_is_released_at_the_end():
    out, english = _run(True, ["Done."])
    assert "".join(out) == "Done." and english is None
