"""What the quality gate guarantees in code, one test per guarantee. Offline: the
checker, the embedder and the rewriter are all stubbed."""

import threading

import pytest

import app.services.content.content_quality as cq
from app.services.content import invariants
from app.services.content.content_quality import (
    ContentQuality, _prose_sentences,
    _split_sentences, craft_signals)


def _rewrite_scores_lower(text):
    return 5 if "rewrite" in text else 40


def gate(detector=_rewrite_scores_lower) -> ContentQuality:
    q = ContentQuality.__new__(ContentQuality)
    q._detector = detector
    q._humanizer = None
    return q


class Checker:
    """A LanguageTool stand-in: records each request, flags every "teh"."""

    def __init__(self, fail=False):
        self.requests, self.fail = [], fail

    def post(self, url, data=None, timeout=None):
        self.requests.append(data["text"])
        if self.fail:
            raise RuntimeError("connection reset")
        text = data["text"]
        matches, at = [], text.find("teh")
        while at >= 0:
            matches.append({"offset": at, "length": 3, "replacements": [{"value": "the"}],
                            "rule": {"id": "EN_TEH", "category": {"name": "Typos"}}})
            at = text.find("teh", at + 1)
        return type("R", (), {"status_code": 200,
                              "json": staticmethod(lambda: {"matches": matches})})()


@pytest.fixture
def checker(monkeypatch):
    c = Checker()
    monkeypatch.setattr(cq, "get_client", lambda: c)
    return c


# 1 · Long content is checked in full and never cut.

def test_long_text_is_checked_in_chunks_and_returned_whole(checker):
    text = "\n\n".join(f"Paragraph {i} says something plain about the job." for i in range(900))
    text += "\n\nThe last line has teh typo."
    out = gate().grammar_check(text)
    assert len(text) > 40000 and len(checker.requests) >= 3
    assert all(len(r) <= 20000 for r in checker.requests)
    assert out["status"] == "verified"
    assert out["corrected"] == text.replace("teh typo", "the typo")


# 2 · Formatting is the document's, not the request's.

MARKDOWN = ("# Title\n"
            "- first item\n"
            "- second item with teh typo\n"
            "| a | b |\n"
            "|---|---|\n"
            "tight line one\n"
            "tight line two\n")


def test_formatting_survives_with_no_issues(checker, monkeypatch):
    monkeypatch.setattr(Checker, "post", lambda self, url, data=None, timeout=None: type(
        "R", (), {"status_code": 200, "json": staticmethod(lambda: {"matches": []})})())
    assert gate().grammar_check(MARKDOWN)["corrected"] == MARKDOWN


def test_a_correction_lands_on_the_original_offsets(checker):
    out = gate().grammar_check(MARKDOWN)
    assert "\n\n" in checker.requests[0]                # lines separated for the checker
    assert out["corrected"] == MARKDOWN.replace("teh", "the")   # ...never in the result


def test_an_edit_that_would_touch_markup_or_a_line_break_is_not_applied():
    text = "**Bold** word\nnext"
    matches = [{"offset": 0, "length": 8, "replacements": [{"value": "Bold"}]},
               {"offset": 13, "length": 1, "replacements": [{"value": " "}]}]
    assert ContentQuality._apply(text, matches) == text


# 3 · Meaning is checked across the whole document, and unavailable is not verified.


# 4 · Names and figures are compared by code.

@pytest.mark.parametrize("before,after", [
    ("Book a call with Agentra today.", "Book a call with Zavoric today."),
    ("Most sites lose 30% of visits.", "Most sites lose 35% of visits."),
    ("Write to hello@acme.io for a quote.", "Write to hi@acme.io for a quote."),
    ("See https://acme.io/pricing first.", "See the pricing page first."),
])
def test_a_changed_fact_is_caught(before, after):
    assert invariants.diff(before, after)


def test_rewording_alone_is_not_a_violation():
    before = "NCA Excavating grades 1,500 square feet in Winchester, VA before the pour."
    after = "Before the pour, NCA Excavating grades 1500 square feet in Winchester, VA."
    assert invariants.diff(before, after) == []


# 5 · Scoring keeps no state between calls.

def test_concurrent_scores_do_not_share_state():
    barrier = threading.Barrier(2)

    def detector(text):
        barrier.wait(timeout=5)
        return 80 if "ai" in text else 5

    q, results = gate(detector), {}
    threads = [threading.Thread(target=lambda t=t: results.__setitem__(t, q.score(t)))
               for t in ("ai text", "human text")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results["ai text"].score == 80 and results["human text"].score == 5
    assert not hasattr(q, "_score_verified") and not hasattr(q, "_worst_section")


def test_a_failed_detector_is_reported_on_that_result_only():
    def broken(text):
        raise RuntimeError("down")
    s = gate(broken).score("some words " * 20)
    assert s.verified is False and s.source == "heuristic"


# 6 · A check that did not run is never reported as clean.

def test_a_spelling_guess_is_reported_never_applied(monkeypatch):
    """"gumline" became "gumlike" in a dental article: the dictionary's first guess."""
    text = "Plaque builds up along the gumline and teh gums swell."

    class Spell(Checker):
        def post(self, url, data=None, timeout=None):
            body, found = data["text"], []
            for word, fix, rule in (("gumline", "gumlike", {"id": "MORFOLOGIK_RULE_EN_US",
                                                          "issueType": "misspelling"}),
                                    ("teh", "the", {"id": "EN_TEH"})):
                if word in body:
                    found.append({"offset": body.find(word), "length": len(word),
                                  "replacements": [{"value": fix}], "rule": rule})
            return type("R", (), {"status_code": 200, "json": staticmethod(
                lambda: {"matches": found, "language": {"code": "en-US"}})})()
    monkeypatch.setattr(cq, "get_client", lambda: Spell())
    out = gate().grammar_check(text)
    assert out["corrected"] == text.replace("teh", "the")
    assert out["spelling_flags"] == ["gumline"] and out["issues"] == 2 and out["fixed"] == 1


def test_an_answer_cut_off_at_the_token_limit_is_never_returned(monkeypatch):
    """DeepSeek thinks inside its budget: an article stopped at "...before anything is
    scheduled," and was accepted whole."""
    from types import SimpleNamespace
    import app.agents.ceo.agent as agent
    from app.services.content import prose_model
    calls = []

    def llm_call(_sync, provider_override=None, **kw):
        calls.append((provider_override, kw["max_tokens"]))
        cut = provider_override == "deepseek"
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content="Half an arti" if cut else "Whole article."),
            finish_reason="length" if cut else "stop")])
    monkeypatch.setattr(agent, "_llm_call", llm_call)
    out = prose_model.prose_complete([{"role": "user", "content": "Write."}],
                                     max_tokens=16000, providers=["deepseek", "cerebras"])
    assert out == "Whole article."
    assert calls == [("deepseek", 16000), ("deepseek", 32000), ("cerebras", 16000)]


def test_grammar_failure_is_failed_not_zero_issues(monkeypatch):
    monkeypatch.setattr(cq, "get_client", lambda: Checker(fail=True))
    out = gate().grammar_check("Some text with teh typo.")
    assert out["status"] == "failed" and out["issues"] is None
    assert out["corrected"] == "Some text with teh typo."


# 7 · Long input is rewritten in chunks; too long is said plainly.


# 8 · Heuristic parsing.

def test_list_items_are_not_prose():
    assert _prose_sentences("- A bullet that is long enough to be a sentence here.\n"
                            "1. A numbered item that is also long enough here.\n"
                            "A real sentence.") == ["A real sentence."]


def test_abbreviations_do_not_end_a_sentence():
    assert _split_sentences("Call Dr. Lee at 9 a.m. tomorrow. Bring e.g. the permit. Done.") == [
        "Call Dr. Lee at 9 a.m. tomorrow.", "Bring e.g. the permit.", "Done."]


def test_smart_apostrophes_count_as_contractions():
    assert craft_signals("It’s done. We’re close. Don’t wait.")["contractions_per_sentence"] == 1.0
