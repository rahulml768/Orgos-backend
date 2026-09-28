"""What the quality gate guarantees in code, one test per guarantee. Offline: the
checker, the embedder and the rewriter are all stubbed."""

import threading

import pytest

import app.services.content.content_quality as cq
from app.services.content import invariants
from app.services.content.content_quality import (
    REWRITE_CHUNK_CHARS, ContentQuality, MeaningCheck, Rewrite, _prose_sentences,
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

def _vectors_by_marker(texts):
    return [[1.0, 0.0] if "CHANGED" not in t else [0.0, 1.0] for t in texts]


def test_a_change_late_in_a_long_piece_fails_the_meaning_check(monkeypatch):
    import app.core.embedding_client as ec
    monkeypatch.setattr(ec, "embed_texts", _vectors_by_marker)
    sections = [f"## Part {i}\n\n" + "Plain sentence about the work. " * 60 for i in range(8)]
    original = "\n\n".join(sections)
    rewrite = "\n\n".join(sections[:-1] + [sections[-1] + " CHANGED"])
    result = ContentQuality.check_meaning(original, rewrite)
    assert result.sections > 1
    assert result.status == "failed"


def test_polish_does_not_pass_when_meaning_could_not_be_checked(monkeypatch):
    q = gate()
    monkeypatch.setattr(q, "grammar_check", lambda t: {"status": "verified", "corrected": t})
    monkeypatch.setattr(q, "humanize", lambda *a: Rewrite("A plain rewrite of it.", "ok"))
    monkeypatch.setattr(q, "check_meaning", lambda *a: MeaningCheck("unavailable"))
    report = q.polish("An original draft of it.")
    assert report["final"] == "A plain rewrite of it."
    assert report["meaning_verified"] is False
    assert report["passed"] is False


# 4 · Names and figures are compared by code.

@pytest.mark.parametrize("before,after", [
    ("Book a call with Zavorik today.", "Book a call with Zavoric today."),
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


def test_polish_refuses_a_rewrite_that_changes_a_name(monkeypatch):
    q = gate()
    monkeypatch.setattr(q, "grammar_check", lambda t: {"status": "verified", "corrected": t})
    monkeypatch.setattr(q, "humanize", lambda *a: Rewrite("Call the team at Zavoric now.", "ok"))
    monkeypatch.setattr(q, "check_meaning", lambda *a: MeaningCheck("verified", 0.99, 1))
    report = q.polish("Call the team at Zavorik now.")
    assert report["final"] == "Call the team at Zavorik now."
    assert report["invariant_violations"] and report["passed"] is False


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

def test_grammar_failure_is_failed_not_zero_issues(monkeypatch):
    monkeypatch.setattr(cq, "get_client", lambda: Checker(fail=True))
    out = gate().grammar_check("Some text with teh typo.")
    assert out["status"] == "failed" and out["issues"] is None
    assert out["corrected"] == "Some text with teh typo."


def test_unverified_grammar_blocks_a_pass(monkeypatch):
    q = gate()
    monkeypatch.setattr(q, "grammar_check", lambda t: {"status": "failed", "issues": None,
                                                       "corrected": t})
    monkeypatch.setattr(q, "humanize", lambda *a: Rewrite("A plain rewrite of it.", "ok"))
    monkeypatch.setattr(q, "check_meaning", lambda *a: MeaningCheck("verified", 0.99, 1))
    report = q.polish("An original draft of it.")
    assert report["grammar_verified"] is False
    assert report["detector_verified"] is True and report["meaning_verified"] is True
    assert report["passed"] is False


# 7 · Long input is rewritten in chunks; too long is said plainly.

def test_long_input_is_rewritten_in_chunks_and_rejoined(monkeypatch):
    q, seen = gate(), []
    monkeypatch.setattr(q, "_rewrite_chunk",
                        lambda chunk, ct: seen.append(chunk) or Rewrite(chunk.upper(), "ok"))
    text = "\n\n".join(f"## Part {i}\n\n" + "A plain sentence. " * 150 for i in range(6))
    out = q.humanize(text)
    assert out.status == "ok" and len(seen) > 1
    assert all(len(c) <= REWRITE_CHUNK_CHARS for c in seen)
    assert all(c.startswith("## Part") for c in seen)       # cut before a heading
    assert out.text.count("## PART") == 6


def test_too_long_input_reports_input_too_large(monkeypatch):
    q = gate()
    monkeypatch.setattr(cq, "MAX_REWRITE_CHUNKS", 1)
    monkeypatch.setattr(q, "grammar_check", lambda t: {"status": "verified", "corrected": t})
    report = q.polish("A plain sentence. " * 1000)
    assert report["error"] == "input_too_large"
    assert report["passed"] is False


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
