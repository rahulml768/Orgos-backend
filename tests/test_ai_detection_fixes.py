"""With a ZeroGPT key, the exact sentences it highlights are sent back to be rewritten,
read from the same request that scored them. Offline: the detector API is stubbed."""

from types import SimpleNamespace

import pytest

import app.services.content.ai_detector as ai

HOOK = "Most families don't start looking for a dentist until something hurts."
PLAIN = "Alamo Family Dentistry sits at 2780 Tapo Canyon Rd Ste A-1B in Simi Valley."


class ZeroGPT:
    """The Business API (zerogpt.com account key), or the RapidAPI reseller."""

    def __init__(self, body=None, rapidapi=False):
        self.calls, self.urls, self.headers = 0, [], []
        self.body = body or (
            {"data": {"is_gpt_generated": 65, "gpt_generated_sentences": [HOOK]}} if rapidapi
            else {"success": True, "data": {"fakePercentage": 65, "h": [HOOK]}})

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls += 1
        self.urls.append(url)
        self.headers.append(headers or {})
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: self.body)


def _use(monkeypatch, api, via="direct"):
    monkeypatch.setattr(ai, "get_client", lambda: api)
    monkeypatch.setattr(ai, "AI_DETECTOR_PROVIDER", "zerogpt")
    monkeypatch.setattr(ai, "AI_DETECTOR_API_KEY", "key")
    monkeypatch.setattr(ai, "ZEROGPT_API", via)
    ai._zerogpt_data.cache_clear()


def test_zerogpt_flags_come_from_the_request_that_scored_them(monkeypatch):
    api = ZeroGPT()
    _use(monkeypatch, api)
    text = f"{HOOK} {PLAIN}"
    assert ai.detect_ai_score(text) == 65
    assert ai.flagged_sentences(text) == [HOOK]
    assert api.calls == 1                                   # one paid request, not two
    assert api.urls[0] == "https://api.zerogpt.com/api/detect/detectText"
    assert api.headers[0].get("ApiKey") == "key"
    monkeypatch.setattr(ai, "AI_DETECTOR_PROVIDER", "gptzero")
    assert ai.flagged_sentences(text) == []                 # only ZeroGPT says which


def test_zerogpt_via_rapidapi_reads_the_same(monkeypatch):
    api = ZeroGPT(rapidapi=True)
    _use(monkeypatch, api, via="rapidapi")
    text = f"{HOOK} {PLAIN}"
    assert ai.detect_ai_score(text) == 65
    assert ai.flagged_sentences(text) == [HOOK]
    assert "rapidapi" in api.urls[0]


def test_an_account_out_of_credits_is_a_failure_not_a_human_score(monkeypatch):
    """The Business API answers 200 with success false and "Not enough credits"."""
    api = ZeroGPT(body={"success": False, "code": 200, "message": "Not enough credits",
                        "data": {}})
    _use(monkeypatch, api)
    with pytest.raises(RuntimeError, match="Not enough credits"):
        ai.detect_ai_score(f"{HOOK} {PLAIN}")
    assert ai.flagged_sentences(f"{HOOK} {PLAIN}") == []


REWRITE = "Most families first call a dentist on the day a tooth starts to ache."


def _pass_writer(monkeypatch, scores, rewrites):
    """A writer whose detector returns `scores` in turn and flags HOOK."""
    import app.core.config as config
    from tests.test_draft_loop import _writer
    monkeypatch.setattr(config, "AI_DETECTOR_PROVIDER", "zerogpt")
    monkeypatch.setattr(ai, "flagged_sentences", lambda text: [HOOK] if HOOK in text else [])
    w, _, _ = _writer(monkeypatch, [], [], {}, "")
    seen, scans = iter(scores), []

    def score(text):
        scans.append(text)
        s = next(seen)
        return SimpleNamespace(verified=True, score=s, sections_clear=s <= 30, worst=s,
                               source="ZeroGPT")
    w._quality = SimpleNamespace(score=score, grammar_check=lambda t: {"status": "verified",
                                                                      "corrected": t})
    replies = iter(rewrites)
    monkeypatch.setattr(w, "_prose_json", lambda *a, **k: next(replies))
    return w, scans


def test_only_the_flagged_sentences_are_rewritten_until_under_the_ceiling(monkeypatch):
    w, scans = _pass_writer(monkeypatch, [65, 22], [{"rewrites": [{"n": 1, "text": REWRITE}]}])
    final, report = w._detector_pass(f"{HOOK} {PLAIN}", keywords=[])
    assert final == f"{REWRITE} {PLAIN}"                      # the rest untouched
    assert report == {"detector_scans": 2, "detector_scores": [65, 22]}


def test_a_clean_first_score_is_the_only_scan(monkeypatch):
    w, scans = _pass_writer(monkeypatch, [18], [])
    final, report = w._detector_pass(f"{HOOK} {PLAIN}", keywords=[])
    assert final == f"{HOOK} {PLAIN}" and report["detector_scans"] == 1


def test_a_rewrite_that_scores_worse_is_not_kept(monkeypatch):
    w, _ = _pass_writer(monkeypatch, [45, 60], [{"rewrites": [{"n": 1, "text": REWRITE}]}])
    final, report = w._detector_pass(f"{HOOK} {PLAIN}", keywords=[])
    assert final == f"{HOOK} {PLAIN}" and report["detector_scores"] == [45, 60]


def test_a_rewrite_that_adds_a_fact_or_spends_a_keyword_is_refused(monkeypatch):
    invented = "Most families wait 14 months before they call Dr. Evans about a tooth."
    w, _ = _pass_writer(monkeypatch, [65], [{"rewrites": [{"n": 1, "text": invented}]}])
    assert w._detector_pass(f"{HOOK} {PLAIN}", keywords=[])[0] == f"{HOOK} {PLAIN}"
    w, _ = _pass_writer(monkeypatch, [65], [{"rewrites": [{"n": 1, "text": REWRITE}]}])
    text = f"{HOOK} {PLAIN}"
    kept = w._detector_pass(text, keywords=["looking for a dentist"])[0]
    assert kept == text                                       # keyword used once, then none


def test_no_detector_means_no_scans(monkeypatch):
    import app.core.config as config
    from tests.test_draft_loop import _writer
    monkeypatch.setattr(config, "AI_DETECTOR_PROVIDER", "")
    w, _, _ = _writer(monkeypatch, [], [], {}, "")
    w._quality = SimpleNamespace(score=lambda t: (_ for _ in ()).throw(AssertionError("scan")))
    assert w._detector_pass("Copy.", keywords=[]) == ("Copy.", {"detector_scans": 0,
                                                                 "detector_scores": []})


def test_one_rewrite_that_invents_is_skipped_and_the_others_kept(monkeypatch):
    other = "Alamo Family Dentistry sits on Tapo Canyon Road in Simi Valley."
    w, _ = _pass_writer(monkeypatch, [65, 20], [{"rewrites": [
        {"n": 1, "text": REWRITE},
        {"n": 2, "text": "Dr. Evans opened the office 14 years ago on Tapo Canyon Road."}]}])
    monkeypatch.setattr(ai, "flagged_sentences",
                        lambda text: [s for s in (HOOK, PLAIN) if s in text])
    final, _ = w._detector_pass(f"{HOOK} {PLAIN}", keywords=[])
    assert final == f"{REWRITE} {PLAIN}"          # the invented one skipped, not all


def test_a_sentence_opening_verb_before_a_place_is_not_a_new_name():
    from app.services.content import invariants
    before = "NCA Excavating is serving Winchester, VA and the towns around it."
    after = "Serving Winchester, VA and the towns around it, NCA Excavating clears land."
    assert not [d for d in invariants.diff(before, after) if "name added" in d]
    assert [d for d in invariants.diff(before, "Catherine Jesse runs NCA Excavating in "
                                               "Winchester, VA.") if "Catherine" in d]


def test_a_note_the_writer_left_itself_blocks_the_draft(monkeypatch):
    from tests.test_draft_loop import _writer
    w, _, _ = _writer(monkeypatch, [], [{"issues": []}], {}, "")
    text = ("# Tear-downs\n\nThe crew caps the gas line first.\n\n## Contractors\n\n"
            "[Duplicate section placeholder to satisfy two references; merge into the "
            "preceding section.]\n\nSee [the permit office](https://example.gov) first.")
    check = w._check_copy(text, request="Write the blog.", sources="", keywords=[], floor=None)
    notes = [b for b in check.blocking if b.startswith("Note left in the copy")]
    assert len(notes) == 1 and "Duplicate section placeholder" in notes[0]  # a link is not one


def test_the_deliberate_missing_figure_marker_is_reported_not_blocked(monkeypatch):
    from tests.test_draft_loop import _writer
    w, _, _ = _writer(monkeypatch, [], [{"issues": []}], {}, "")
    text = "# Case study\n\nThe rollout saved [PLACEHOLDER - needs a real figure] each month."
    check = w._check_copy(text, request="Write it.", sources="", keywords=[], floor=None)
    assert not [b for b in check.blocking if b.startswith("Note left in the copy")]


GARBLED = "Lead follow-up tolerates fine to tune before it is fit for use."


def test_a_sentence_that_does_not_parse_blocks_the_draft(monkeypatch):
    """LanguageTool passed it and the audit missed it; the detector scored the draft 18%."""
    from tests.test_draft_loop import _writer
    w, _, _ = _writer(monkeypatch, [], [{"issues": []}], {}, "")
    monkeypatch.setattr(w, "_unclear_sentences", lambda text: [GARBLED])
    text = f"# Leads\n\nThe crew answers every inquiry the same day. {GARBLED}"
    check = w._check_copy(text, request="Write it.", sources="", keywords=[], floor=None)
    assert any(b.startswith("Unclear sentence") and GARBLED in b for b in check.blocking)


def test_the_sense_check_quotes_only_what_is_in_the_copy(monkeypatch):
    from tests.test_draft_loop import _writer
    w, _, _ = _writer(monkeypatch, [], [], {}, "")
    monkeypatch.undo()
    w._editorial_json = lambda *a, **k: {"unclear": [GARBLED, "A sentence it made up."]}
    assert w._unclear_sentences(f"Intro. {GARBLED}") == [GARBLED]
    w._editorial_json = lambda *a, **k: {}
    assert w._unclear_sentences("Anything.") is None          # did not run, not clean


def test_a_rewrite_that_does_not_make_sense_is_skipped(monkeypatch):
    w, _ = _pass_writer(monkeypatch, [65, 20], [{"rewrites": [{"n": 1, "text": GARBLED}]}])
    monkeypatch.setattr(w, "_unclear_sentences", lambda text: [GARBLED])
    final, report = w._detector_pass(f"{HOOK} {PLAIN}", keywords=[])
    assert final == f"{HOOK} {PLAIN}" and report["detector_scans"] == 1


def test_a_rewrite_that_repeats_a_sentence_already_there_is_refused():
    from app.agents.marketing.quality_gate import QualityGateMixin
    current = ("Write the list down before looking at any software for the business. It shows "
               "which tasks repeat on a schedule and which ones need judgment from the owner. "
               "The tasks that repeat are the candidates for automation in the first month.")
    candidate = current.replace(
        "It shows which tasks",
        "Writing the list down before looking at any software for the business shows which tasks")
    assert "repeats" in QualityGateMixin._rewrite_refused(current, candidate, [])
