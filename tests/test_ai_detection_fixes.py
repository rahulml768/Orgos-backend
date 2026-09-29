"""With a ZeroGPT key, the exact sentences it highlights are sent back to be rewritten,
read from the same request that scored them. Offline: the detector API is stubbed."""

from types import SimpleNamespace

import app.services.content.ai_detector as ai

HOOK = "Most families don't start looking for a dentist until something hurts."
PLAIN = "Alamo Family Dentistry sits at 2780 Tapo Canyon Rd Ste A-1B in Simi Valley."


class ZeroGPT:
    def __init__(self):
        self.calls = 0

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls += 1
        data = {"is_gpt_generated": 65, "gpt_generated_sentences": [HOOK]}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": data})


def test_zerogpt_flags_come_from_the_request_that_scored_them(monkeypatch):
    api = ZeroGPT()
    monkeypatch.setattr(ai, "get_client", lambda: api)
    monkeypatch.setattr(ai, "AI_DETECTOR_PROVIDER", "zerogpt")
    monkeypatch.setattr(ai, "AI_DETECTOR_API_KEY", "key")
    ai._zerogpt_data.cache_clear()
    text = f"{HOOK} {PLAIN}"
    assert ai.detect_ai_score(text) == 65
    assert ai.flagged_sentences(text) == [HOOK]
    assert api.calls == 1                                   # one paid request, not two
    monkeypatch.setattr(ai, "AI_DETECTOR_PROVIDER", "gptzero")
    assert ai.flagged_sentences(text) == []                 # only ZeroGPT says which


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
