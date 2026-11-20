"""A Gemini key is not Veo. A project without video answers 404 to every Veo name, so the
founder was asked to approve a clip that could never be made. The key's own model list
decides, before anyone is asked. Mocked: no network."""

import pytest

import app.services.content.asset_generation_service as ags
from app.agents.marketing.creative_designer import CreativeDesigner
from app.services.content.asset_generation_service import AssetGenerationService


class _Resp:
    def __init__(self, status, payload=None):
        self.status_code, self._payload = status, payload or {}

    def json(self):
        return self._payload


def _listing(monkeypatch, pages, calls):
    class _Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, **kw):
            calls.append(kw.get("params", {}).get("pageToken"))
            return pages.pop(0)

    monkeypatch.setattr(ags.httpx, "Client", _Client)
    monkeypatch.setattr(ags, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(ags, "_VEO_SEEN", {"at": 0.0, "models": None})


def _model(name, *methods):
    return {"name": f"models/{name}", "supportedGenerationMethods": list(methods)}


def test_a_key_that_lists_no_veo_offers_no_video(monkeypatch):
    calls: list = []
    _listing(monkeypatch, [_Resp(200, {"models": [_model("gemini-3.1-flash-image", "generateContent")]})], calls)
    monkeypatch.setattr(ags, "ZEROG_API_KEY", "")
    monkeypatch.setattr(ags, "VIDEO_PROVIDER", "auto")
    assert ags.veo_models() == ()
    assert AssetGenerationService._video_order() == []
    assert AssetGenerationService.__new__(AssetGenerationService).video_available() is False
    assert len(calls) == 1                                    # asked once, then remembered


def test_the_veo_models_the_key_lists_are_the_ones_tried_and_every_page_is_read(monkeypatch):
    calls: list = []
    first, second = ags._VEO_MODELS[0], ags._VEO_MODELS[1]
    _listing(monkeypatch, [
        _Resp(200, {"models": [_model(second, "predictLongRunning")], "nextPageToken": "p2"}),
        _Resp(200, {"models": [_model(first, "predictLongRunning")]}),
    ], calls)
    assert ags.veo_models() == (first, second)                # our order, not the listing's
    assert calls == [None, "p2"]
    monkeypatch.setattr(ags, "ZEROG_API_KEY", "")
    monkeypatch.setattr(ags, "VIDEO_PROVIDER", "auto")
    assert AssetGenerationService._video_order() == ["gemini"]


@pytest.mark.parametrize("status", [403, 500])
def test_a_listing_that_fails_says_nothing_and_is_asked_again(monkeypatch, status):
    calls: list = []
    _listing(monkeypatch, [_Resp(status), _Resp(status)], calls)
    assert ags.veo_models() == ags._VEO_MODELS
    assert ags.veo_models() == ags._VEO_MODELS
    assert len(calls) == 2


def test_no_key_lists_nothing_and_asks_nobody(monkeypatch):
    monkeypatch.setattr(ags, "GEMINI_API_KEY", "")
    monkeypatch.setattr(ags.httpx, "Client", lambda *a, **k: pytest.fail("no key, no call"))
    assert ags.veo_models() == ()


def test_jordan_does_not_ask_the_founder_to_approve_a_clip_nothing_can_make(monkeypatch):
    j = CreativeDesigner.__new__(CreativeDesigner)
    j.company_id, j.node = "co", {"role": "creative_designer"}
    j._assets = type("A", (), {"video_available": lambda self: False})()
    monkeypatch.setattr("app.services.workflow.approval_service.ApprovalService",
                        lambda: pytest.fail("nothing to approve"))
    result, action = j._generate_video({"concept": "tasks approved one by one", "seconds": 6})
    assert action["type"] == "error"
    assert "Nothing was queued for approval" in result["error"]
