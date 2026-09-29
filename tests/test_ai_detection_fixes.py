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


def test_the_fix_instruction_quotes_the_flagged_sentences(monkeypatch):
    import app.core.config as config
    from tests.test_draft_loop import _writer
    monkeypatch.setattr(config, "AI_DETECTOR_PROVIDER", "zerogpt")
    monkeypatch.setattr(ai, "flagged_sentences", lambda text: [HOOK, "Not in this copy."])
    w, _, _ = _writer(monkeypatch, [], [], {}, "")
    w._quality = SimpleNamespace(score=lambda text: SimpleNamespace(
        verified=True, score=65, sections_clear=False, worst=65, source="ZeroGPT"))
    issue = w._real_detector_issue(f"{HOOK} {PLAIN}")
    assert issue.startswith("ZeroGPT reads this as 65% AI") and f'"{HOOK}"' in issue
    assert "Not in this copy" not in issue
