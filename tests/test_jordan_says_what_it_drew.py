"""Jordan describes the picture that was drawn, not the brief; a no-text picture carries no
maker's marks; and the server it runs on can launch the browser its creatives are drawn with.
Mocked: no model, no network."""

import re
from pathlib import Path

from app.agents.marketing.creative_designer import CreativeDesigner
from app.services.content.asset_generation_service import AssetGenerationService

ROOT = Path(__file__).resolve().parents[1]


def _jordan(qa):
    j = CreativeDesigner.__new__(CreativeDesigner)
    j.company_id, j.node, j._generated_assets = "co", {"role": "creative_designer"}, []
    j._brand_palette = lambda: []
    j._art_direct_scene = lambda scene, platform, rejected="": {
        "image_prompt": "a founder at a desk, faint holographic panels behind", "concept": "time back"}
    j._assets = type("A", (), {"generate_image": lambda self, *a, **k: {
        "success": True, "asset_id": "a1", "file_path": "x.png"}})()
    j._fit_to_platform = lambda *a: None
    j._inspect_design = lambda *a, **k: qa
    j._record_asset = lambda **k: None
    return j


def test_the_reply_is_told_what_the_picture_shows_not_what_was_asked():
    qa = {"pass": True, "shows": "A woman drinking coffee at a wooden desk beside a steel rack."}
    result, _ = _jordan(qa)._generate_scene_image({"scene": "calm founder morning", "platform": "instagram"})
    assert result["what_it_shows"] == qa["shows"]
    assert "from what_it_shows" in result["instruction"]


def test_a_picture_with_no_text_carries_no_maker_s_mark():
    prompt = AssetGenerationService.__new__(AssetGenerationService)._build_image_prompt(
        "a founder at a desk", "general", "instagram", "", None)
    assert "no maker's mark on a laptop lid" in prompt


def test_a_failed_creative_is_not_promised_a_redo_nobody_scheduled():
    src = (ROOT / "app/agents/marketing/creative_designer.py").read_text(encoding="utf-8")
    joined = re.sub(r'"\s*\n\s*"', "", src)             # adjacent string literals, as Python reads them
    assert "nothing is re-rendering now, so never say you will" in joined


def test_every_deploy_makes_sure_the_browser_is_there_and_says_when_it_is_not():
    deploy = (ROOT / "deploy/deploy.sh").read_text(encoding="utf-8")
    assert "playwright install --only-shell chromium" in deploy
    assert "playwright install-deps chromium" in deploy
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "/health/renderer" in ci and '"renderer":true' in ci


def _planned(plan, assets, called):
    j = CreativeDesigner.__new__(CreativeDesigner)
    j._plan, j._generated_assets = plan, assets
    j._call_cache = {f"{t}|{{}}": 1 for t in called}
    return j._plan_shortfall()


def test_a_picture_already_delivered_is_not_followed_by_another_from_the_same_family():
    made = [{"asset_id": "a1", "tool": "design_creative"}]
    assert _planned(["design_creative", "find_existing_assets", "generate_scene_image"],
                    made, ["design_creative"]) == []


def test_a_clip_after_a_still_is_still_owed():
    made = [{"asset_id": "a1", "tool": "design_creative"}]
    assert _planned(["design_creative", "generate_video"], made, ["design_creative"]) == ["generate_video"]


def test_nothing_delivered_means_the_plan_is_still_owed():
    assert _planned(["design_creative", "generate_scene_image"], [], ["design_creative"]) == [
        "generate_scene_image"]


def test_a_recorded_asset_names_the_tool_that_made_it():
    j = CreativeDesigner.__new__(CreativeDesigner)
    j._generated_assets, j._dispatching = [], "generate_scene_image"
    j._record_asset(asset_id="a1", platform="instagram", prompt="p")
    assert j._generated_assets[0]["tool"] == "generate_scene_image"


def test_the_canvas_brief_draw_and_check_keep_other_brands_and_invented_badges_out():
    import app.services.content.canvas_designer as cd
    assert "The layout adds no words of its own" in cd._BRIEF
    assert 'never a placeholder like "yourcompany.com"' in cd._BRIEF
    draw = cd._DRAW.format(platform="linkedin", company="Our Co", layout="x", section_note="",
                           texts="- a", palette="#ffffff", website_rule="")
    assert "Any page or browser shown is Our Co's own" in draw
    check = cd._CHECK.format(texts="- a", company="Our Co", website="ourco.example",
                             palette="#ffffff", site_note="")
    assert "not Our Co's own, placeholders like yourcompany.com included" in check


def test_the_canvas_check_names_the_company_it_is_checking(monkeypatch, tmp_path):
    import app.services.content.canvas_designer as cd
    asked = []
    monkeypatch.setattr("app.core.vision.describe_image", lambda b64, q, **k: asked.append(q) or
                        '{"texts_seen": ["Plan less"], "misspelled_or_garbled": [], "bad_extra_text": [],'
                        ' "logo_ok": true, "polished": true, "issues": []}')
    img = tmp_path / "c.png"
    img.write_bytes(b"PNG")
    agent = type("J", (), {"_company_name": lambda self: "Our Co",
                           "_json_blob": staticmethod(CreativeDesigner._json_blob)})()
    assert cd._check(agent, str(img), ["Plan less"], "Plan less")["pass"] is True
    assert "not Our Co's own" in asked[0]


def test_the_art_director_is_told_ai_is_never_a_robot():
    src = (ROOT / "app/agents/marketing/creative_designer.py").read_text(encoding="utf-8")
    joined = re.sub(r'"\s*\n\s*"', "", src)
    assert "AI is never a robot, android, humanoid, hologram" in joined


def _qa_with(monkeypatch, tmp_path, eyes_say):
    from PIL import Image
    img = tmp_path / "x.png"
    Image.new("RGB", (1200, 628), (240, 230, 240)).save(img)
    monkeypatch.setattr("app.core.gemini_client.gemini_is_resting", lambda: False)
    monkeypatch.setattr("app.core.vision.describe_image", lambda *a, **k: eyes_say)
    j = CreativeDesigner.__new__(CreativeDesigner)
    j.company_id = "co"
    j._load_brand_identity = lambda: {}
    return j._inspect_design("", file_path=str(img), intended_platform="linkedin")


def test_a_design_nobody_looked_at_is_marked_unreviewed(monkeypatch, tmp_path):
    qa = _qa_with(monkeypatch, tmp_path, "[Image analysis is temporarily unavailable.]")
    assert qa["unreviewed"] is True


def test_a_design_the_eyes_saw_is_reviewed(monkeypatch, tmp_path):
    qa = _qa_with(monkeypatch, tmp_path, '{"pass": true, "legible": true, "balanced": true, '
                  '"social_ready": true, "issues": [], "shows": "A pale lilac card."}')
    assert qa["unreviewed"] is False and qa["shows"] == "A pale lilac card."


def test_an_unreviewed_scene_is_never_called_ready():
    result, _ = _jordan({"pass": True, "unreviewed": True, "shows": ""})._generate_scene_image(
        {"scene": "calm founder morning", "platform": "instagram"})
    assert "has not been reviewed by eye" in result["instruction"]
    assert "it can go with the post" not in result["instruction"]
