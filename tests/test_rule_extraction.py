"""Turning "not like that" into something the next draft can obey.

A rejection with feedback is the most valuable thing a founder gives this product: they
looked at real work, decided it was wrong, and said why. Measured on this workspace, 14
rejections had arrived and what was stored from them was 14 of these -

    "Rejected inbound_reply 'Reply to rushil.sehgal@nucleoanalytics.com: Re: Invitation:
     Quick discussion @ Fri 14 Aug 2026 12pm...': Hand-edited test content. Revise future
     work to address this feedback."

- and all 14 were being read into the system prompt on every turn as though they were
  rules. A model cannot follow that except by being strange about one person.

So the tests are about the two halves of the fix: that a real rule survives, and that
everything which is not a rule is thrown away. The second half is the larger one - most
feedback is about the one thing in front of them, and a store of five true rules beats
forty that were nearly true.
"""

import app.services.memory.rule_extraction as mod
from app.services.memory.rule_extraction import MAX_RULE_CHARS, _names_somebody, extract_rule


def _model(monkeypatch, rule):
    """Fix what the model returns, so the checks around it are what is being tested."""
    import json

    class Resp:
        class c0:
            class message:
                content = json.dumps({"rule": rule, "why": "x"})
        choices = [c0]

    import app.agents.ceo.agent as ceo

    monkeypatch.setattr(ceo, "_llm_call", lambda *a, **k: Resp)


# ── A real rule survives ─────────────────────────────────────────────────────

def test_a_general_instruction_is_kept(monkeypatch):
    _model(monkeypatch, "Never state a delivery time that is not written on our own site.")
    out = extract_rule("this claims we deliver in 2 days, we never said that")

    assert out == "Never state a delivery time that is not written on our own site."


# ── Everything that is not a rule is dropped ─────────────────────────────────

def test_no_rule_means_no_rule(monkeypatch):
    """The common answer, and the honest one."""
    _model(monkeypatch, None)
    assert extract_rule("the date on this is wrong, should be the 12th") is None


def test_the_word_null_is_not_a_rule(monkeypatch):
    _model(monkeypatch, "null")
    assert extract_rule("some feedback that is long enough to pass") is None


def test_feedback_too_short_to_have_said_why_never_reaches_the_model(monkeypatch):
    """'no' is a rejection, not a reason - and asking a model to generalise from it is
    asking it to make something up."""
    called = []
    import app.agents.ceo.agent as ceo

    monkeypatch.setattr(ceo, "_llm_call",
                        lambda *a, **k: called.append(1) or (_ for _ in ()).throw(
                            AssertionError("should not have asked")))

    assert extract_rule("no") is None
    assert extract_rule("") is None
    assert extract_rule(None) is None
    assert called == []


def test_a_model_that_did_not_answer_teaches_nothing(monkeypatch):
    """A rule that cannot be checked is worse than none: it shapes everything written
    afterwards and nobody connects the two."""
    import app.agents.ceo.agent as ceo

    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(ceo, "_llm_call", boom)
    assert extract_rule("something long enough to be real feedback here") is None


# ── A rule may not be about one person ───────────────────────────────────────

def test_a_rule_naming_an_address_is_refused(monkeypatch):
    _model(monkeypatch, "Be careful when replying to rushil.sehgal@nucleoanalytics.com.")
    assert extract_rule("careful with that one, he's sensitive") is None


def test_a_rule_quoting_a_subject_is_refused(monkeypatch):
    """A quoted fragment is almost always the subject line it came from."""
    _model(monkeypatch, "Do not reply to 'Re: Invitation: Quick discussion' threads.")
    assert extract_rule("this thread should not have been answered at all") is None


def test_a_rule_carrying_a_date_is_about_one_occasion(monkeypatch):
    _model(monkeypatch, "Do not offer times on 14 Aug 2026 before 12pm.")
    assert extract_rule("that morning does not work for me at all") is None


def test_a_paragraph_is_not_a_rule(monkeypatch):
    _model(monkeypatch, "Do not do this. " * 30)
    assert extract_rule("long explanation of what went wrong here") is None


# ── The structural check on its own ──────────────────────────────────────────

def test_what_counts_as_naming_somebody():
    assert _names_somebody("Reply from sales@acme.com only") is True
    assert _names_somebody("See https://acme.com/terms first") is True
    assert _names_somebody("Never answer 'Development Kickoff' threads") is True
    assert _names_somebody("Do not offer slots before 2026-08-20") is True

    assert _names_somebody("Keep replies to a few sentences.") is False
    assert _names_somebody("Never state a price that is not on our site.") is False


def test_a_rule_may_still_carry_a_small_number():
    """'a few sentences' is a rule; '2 days' inside one is not a date."""
    assert _names_somebody("Keep replies under 3 sentences.") is False


def test_the_length_cap_is_a_sentence_not_a_paragraph():
    assert MAX_RULE_CHARS <= 200


# ── The log line no longer becomes guidance ──────────────────────────────────

def test_a_rejection_record_is_not_written_to_preferences():
    """It names one recipient and quotes one subject, and preferences are read into the
    system prompt on every single turn."""
    import inspect

    from app.services.memory.learning_service import LearningService

    src = inspect.getsource(LearningService._save_lesson)
    assert "_preferences.add" not in src


def test_the_generalisable_half_is_what_gets_stored():
    import inspect

    from app.services.memory.learning_service import LearningService

    src = inspect.getsource(LearningService.capture_approval_rejection)
    assert "extract_rule" in src
    assert 'kind="preference"' in src
