"""Jordan's pictures and clips on the Gemini key: Nano Banana for images, Veo for video."""

from __future__ import annotations

import base64

import app.services.content.asset_generation_service as ags
from app.services.content.asset_generation_service import AssetGenerationService


class _Resp:
    def __init__(self, status, payload=None, content=b""):
        self.status_code, self._payload, self.content = status, payload or {}, content
        self.text = str(payload)

    def json(self):
        return self._payload


class _Client:
    """Replays scripted responses; records every URL hit."""

    def __init__(self, script, seen):
        self.script, self.seen = script, seen

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def post(self, url, **kw):
        self.seen.append(("POST", url))
        return self.script["POST"].pop(0)

    def get(self, url, **kw):
        self.seen.append(("GET", url))
        return self.script["GET"].pop(0)


def _svc(monkeypatch, script, seen):
    monkeypatch.setattr(ags, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(ags.httpx, "Client", lambda *a, **k: _Client(script, seen))
    monkeypatch.setattr(ags.time, "sleep", lambda s: None)
    return AssetGenerationService.__new__(AssetGenerationService)


def test_veo_skips_a_retired_model_polls_and_downloads(monkeypatch):
    seen: list = []
    done = {"done": True, "response": {"generateVideoResponse": {
        "generatedSamples": [{"video": {"uri": "https://files.example/v.mp4"}}]}}}
    script = {"POST": [_Resp(404), _Resp(200, {"name": "operations/abc"})],
              "GET": [_Resp(200, {"done": False}), _Resp(200, done), _Resp(200, content=b"MP4")]}
    svc = _svc(monkeypatch, script, seen)

    data, meta, err = svc._veo_video("a founder at a desk", 5, "16:9", None)

    assert (data, err) == (b"MP4", "")
    assert meta["model"] == ags._VEO_MODELS[1] and meta["seconds"] == 6
    assert seen[0][1].endswith(f"{ags._VEO_MODELS[0]}:predictLongRunning")
    assert seen[2][1].endswith("/operations/abc")


def test_veo_filtered_prompt_is_reported_not_crashed(monkeypatch):
    script = {"POST": [_Resp(200, {"name": "operations/x"})],
              "GET": [_Resp(200, {"done": True, "response": {}})]}
    svc = _svc(monkeypatch, script, [])
    data, _, err = svc._veo_video("x", 8, "9:16", None)
    assert data is None and "filtered" in err


def test_gemini_image_moves_past_a_missing_model(monkeypatch):
    seen: list = []
    img = base64.b64encode(b"PNG").decode()
    ok = {"candidates": [{"content": {"parts": [{"inlineData": {"data": img}}]}}]}
    script = {"POST": [_Resp(404), _Resp(200, ok)], "GET": []}
    svc = _svc(monkeypatch, script, seen)

    assert svc._call_gemini_image("a poster", "1:1") == b"PNG"
    assert ags._GEMINI_IMAGE_MODELS[1] in seen[1][1]


def test_a_reply_in_words_moves_to_the_next_model_and_says_why(monkeypatch):
    seen: list = []
    img = base64.b64encode(b"PNG").decode()
    words = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Here is a poster idea"}]}}]}
    ok = {"candidates": [{"content": {"parts": [{"inlineData": {"data": img}}]}}]}
    svc = _svc(monkeypatch, {"POST": [_Resp(200, words), _Resp(200, ok)], "GET": []}, seen)
    assert svc._call_gemini_image("a poster", "1:1") == b"PNG"
    assert len(seen) == 2

    seen.clear()
    svc = _svc(monkeypatch, {"POST": [_Resp(200, words)] * len(ags._GEMINI_IMAGE_MODELS), "GET": []}, seen)
    assert svc._call_gemini_image("a poster", "1:1") is None
    assert "STOP: Here is a poster idea" in svc._last_image_error


def test_a_safety_block_is_not_tried_on_every_model(monkeypatch):
    seen: list = []
    blocked = {"candidates": [{"finishReason": "IMAGE_SAFETY", "content": {"parts": []}}]}
    svc = _svc(monkeypatch, {"POST": [_Resp(200, blocked)], "GET": []}, seen)
    assert svc._call_gemini_image("a poster", "1:1") is None
    assert len(seen) == 1 and "IMAGE_SAFETY" in svc._last_image_error


def test_video_falls_back_to_zerog_when_veo_declines(monkeypatch):
    monkeypatch.setattr(ags, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(ags, "ZEROG_API_KEY", "z")
    monkeypatch.setattr(ags, "VIDEO_PROVIDER", "auto")
    monkeypatch.setattr(ags, "veo_models", lambda: ags._VEO_MODELS)
    svc = AssetGenerationService.__new__(AssetGenerationService)
    svc._veo_video = lambda *a: (None, {}, "Veo refused (429)")
    svc._zerog_video = lambda *a: (b"MP4", {"model": "seedance"}, "")
    stored = {}
    svc._store_video = lambda company_id, data, **kw: stored.update(kw, data=data) or {"success": True}

    assert svc.generate_video("co", prompt="p", seconds=5)["success"]
    assert stored["data"] == b"MP4" and stored["model"] == "seedance"


def test_gemini_leads_both_chains(monkeypatch):
    assert AssetGenerationService._PROVIDER_ORDER[0] == "gemini"
    monkeypatch.setattr(ags, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(ags, "ZEROG_API_KEY", "z")
    monkeypatch.setattr(ags, "VIDEO_PROVIDER", "auto")
    monkeypatch.setattr(ags, "veo_models", lambda: ags._VEO_MODELS)
    assert AssetGenerationService._video_order() == ["gemini", "zerog"]
    assert AssetGenerationService._veo_aspect("instagram", "720p") == "9:16"
    assert AssetGenerationService._veo_aspect("linkedin", "720p") == "16:9"


# ── An image with no text needs no headline ──────────────────────────────────

def _jordan(qa_pass=True):
    from app.agents.marketing.creative_designer import CreativeDesigner
    j = CreativeDesigner.__new__(CreativeDesigner)
    j.company_id, j.node, j._generated_assets = "co", {"department_id": None}, []
    calls: list = []

    class _Assets:
        def generate_image(self, company_id, **kw):
            calls.append(kw)
            return {"success": True, "asset_id": "a1", "file_path": "/tmp/a1.png"}

    j._assets = _Assets()
    j._brand_palette = lambda: ["#5B3DF5"]
    j._inspect_design = lambda *a, **k: calls.append({"qa": k}) or {"pass": qa_pass}
    return j, calls


def test_no_text_linkedin_image_is_made_without_a_headline():
    """Live: 'one LinkedIn image, no text' - every tool Jordan had wanted a headline, so
    he asked the founder whether to invent a placeholder one."""
    j, calls = _jordan()
    result, action = j._generate_scene_image(
        {"scene": "a founder handing a stack of tasks to a calm team of AI colleagues"})

    gen = calls[0]
    assert gen["text_in_image"] is None and gen["aspect_ratio"] == "1.91:1"
    assert "#5B3DF5" in gen["prompt"]
    assert calls[1]["qa"]["text_free"] is True
    assert result["success"] and j._generated_assets[0]["asset_id"] == "a1"
    assert action["type"] == "scene_image"


def test_scene_image_is_one_of_jordans_tools():
    from app.agents.marketing.creative_designer import CreativeDesigner
    j = CreativeDesigner.__new__(CreativeDesigner)
    names = [t["function"]["name"] if "function" in t else t.get("name") for t in j._extra_tools()]
    assert "generate_scene_image" in names


def test_no_text_brief_turns_headline_tools_toward_scene_image():
    """Live: with generate_scene_image available, 'no text' still went down the branded
    path, found no logo, and asked the founder to send one."""
    from app.agents.marketing.creative_designer import CreativeDesigner
    j = CreativeDesigner.__new__(CreativeDesigner)
    for task in ("Make one LinkedIn image. No text in the image.",
                 "craft a text-free LinkedIn image", "image without any words"):
        j._task = task
        for tool_name in ("design_creative",):
            out, action = j._before_dispatch(tool_name, {"background": "a desk"})
            assert out["use_instead"] == "generate_scene_image", (task, tool_name)


def test_a_headline_brief_is_not_redirected():
    from app.agents.marketing.creative_designer import CreativeDesigner
    j = CreativeDesigner.__new__(CreativeDesigner)
    j._task = "A LinkedIn graphic that says 'Delegate the work'"
    assert not j._wants_no_text({"headline": "Delegate the work"})


def test_a_logo_lost_with_the_disk_is_read_again_once(tmp_path, monkeypatch):
    """Colours live in the database, the logo on disk; a fresh deploy kept one and lost
    the other, and Jordan asked the founder to send a logo we had already read."""
    from app.agents.marketing.creative_designer import CreativeDesigner
    monkeypatch.setattr(ags, "_STORAGE_ROOT", tmp_path)
    j = CreativeDesigner.__new__(CreativeDesigner)
    j.company_id = "co"
    j._company_website = lambda: "https://agentra.live"
    fetched = []

    class _Assets:
        def fetch_brand_from_site(self, company_id, url):
            fetched.append(url)
            d = tmp_path / company_id / "brand"
            d.mkdir(parents=True)
            (d / "logo.png").write_bytes(b"PNG")
            return {"success": True}

    j._assets = _Assets()
    assert j._brand_logo_path() == str(tmp_path / "co" / "brand" / "logo.png")
    assert j._brand_logo_path() and fetched == ["https://agentra.live"]


def test_logo_refetch_is_tried_once_per_run(tmp_path, monkeypatch):
    from app.agents.marketing.creative_designer import CreativeDesigner
    monkeypatch.setattr(ags, "_STORAGE_ROOT", tmp_path)
    j = CreativeDesigner.__new__(CreativeDesigner)
    j.company_id = "co"
    j._company_website = lambda: "https://agentra.live"
    calls = []
    j._assets = type("A", (), {"fetch_brand_from_site": lambda self, c, u: calls.append(u) or {}})()
    marks = []
    monkeypatch.setattr("app.services.content.deck_pictures.site_pictures",
                        lambda site: marks.append(site) or {"logo": None, "pictures": []})
    assert j._brand_logo_path() is None and j._brand_logo_path() is None
    assert len(calls) == 1 and len(marks) == 1


def test_a_site_that_refuses_the_plain_read_still_gives_its_mark(tmp_path, monkeypatch):
    """A bot wall turned the logo re-fetch away, so no post could have a picture; the mark
    the site labels as its own, read as a browser reads the page, becomes the logo."""
    from PIL import Image
    from types import SimpleNamespace
    from app.agents.marketing.creative_designer import CreativeDesigner
    monkeypatch.setattr(ags, "_STORAGE_ROOT", tmp_path)
    j = CreativeDesigner.__new__(CreativeDesigner)
    j.company_id = "co"
    j._company_website = lambda: "https://shop.example"
    j._assets = type("A", (), {"fetch_brand_from_site": lambda self, c, u: {}})()
    mark = SimpleNamespace(image=Image.new("RGBA", (128, 128), (0, 0, 0, 255)))
    monkeypatch.setattr("app.services.content.deck_pictures.site_pictures",
                        lambda site: {"logo": mark, "pictures": []})
    path = j._brand_logo_path()
    assert path and path.endswith("logo.png")


def test_a_16_9_jpeg_becomes_a_linkedin_sized_png(tmp_path):
    """Gemini draws 16:9 for LinkedIn's 1.91:1 and may return JPEG under our .png name;
    QA failed both, so the scene was never shown and Jordan described one instead."""
    from PIL import Image
    from app.agents.marketing.creative_designer import CreativeDesigner
    f = tmp_path / "a.png"
    Image.new("RGB", (1600, 900), "purple").save(f, format="JPEG")

    CreativeDesigner._fit_to_platform(str(f), "linkedin")

    assert CreativeDesigner._png_dimensions(f) == (1200, 628)


def test_a_failed_qa_still_shows_the_picture():
    j, calls = _jordan(qa_pass=False)
    result, _ = j._generate_scene_image({"scene": "a calm office"})
    assert j._generated_assets and result["qa_pass"] is False


def test_every_jordan_tool_is_reachable_through_some_family():
    """generate_scene_image was added to the tool list and to no family, so the scoper
    removed it from every run and Jordan never saw it."""
    from app.agents.marketing.creative_designer import CreativeDesigner
    j = CreativeDesigner.__new__(CreativeDesigner)
    in_a_family = {t for _, tools in j._capability_families().values() for t in tools}
    names = {t["function"]["name"] for t in j._extra_tools()}
    assert names - in_a_family == set()


def test_scene_image_survives_scoping_for_the_live_request():
    from app.agents.marketing.creative_designer import CreativeDesigner
    j = CreativeDesigner.__new__(CreativeDesigner)
    for fam in ("BRAND", "GRAPHIC"):
        j._open_families = {fam}
        scoped = j._scope_tools(j._extra_tools(), "one LinkedIn image, no text")
        assert "generate_scene_image" in {t["function"]["name"] for t in scoped}, fam


def test_a_gemini_refusal_is_not_hidden_behind_the_last_providers_error(monkeypatch):
    """Live: Gemini failed, Hugging Face's DNS error came back alone, and the founder was
    told the image service was 'unreachable' with nothing to act on."""
    monkeypatch.setattr(ags, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(ags, "HF_TOKEN", "h")
    monkeypatch.setattr(ags, "RECRAFT_API_KEY", "")
    monkeypatch.setattr(ags, "ZEROG_API_KEY", "")
    monkeypatch.setattr(ags, "IMAGE_PROVIDER", "auto")
    svc = AssetGenerationService.__new__(AssetGenerationService)

    def gem(*a, **k):
        svc._last_image_error = "Gemini image generation failed (403): API key not valid"
    def hf(*a, **k):
        svc._last_image_error = "HF request failed: Name or service not known"
    svc._call_gemini_image = gem
    svc._call_imagen = lambda *a, **k: None
    svc._call_huggingface = hf

    out = svc.generate_image("co", prompt="a desk", platform="linkedin")

    assert not out["success"]
    assert "gemini: Gemini image generation failed (403)" in out["error"]
    assert "huggingface: HF request failed" in out["error"]


def test_a_rerolled_scene_replaces_the_earlier_one_on_screen():
    """Live: 'one LinkedIn image' came back as a 4-slide carousel of re-rolls."""
    j, _ = _jordan(qa_pass=False)
    ids = iter(["a1", "a2", "a3"])
    j._assets.generate_image = lambda company_id, **kw: {
        "success": True, "asset_id": next(ids), "file_path": "/tmp/x.png"}
    for _ in range(3):
        j._generate_scene_image({"scene": "a calm office"})
    assert [a["asset_id"] for a in j._generated_assets] == ["a3"]


def test_scene_prompt_rules_out_the_robot_trope():
    """Live: 'AI employees' came back as a chrome humanoid robot beside the founder."""
    j, calls = _jordan()
    j._generate_scene_image({"scene": "a founder delegating work to AI employees"})
    assert "Never depict AI as a robot" in calls[0]["prompt"]
