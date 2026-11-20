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
