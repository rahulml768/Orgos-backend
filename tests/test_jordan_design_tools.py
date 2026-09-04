"""Jordan's five new design jobs: resize math, aliases, and tool surface."""

from io import BytesIO
from unittest.mock import MagicMock

import pytest

from app.agents.marketing.creative_designer import CreativeDesigner
from app.services.content.image_adapt import (
    DEFAULT_ADAPT_PLATFORMS,
    adapt_image_bytes,
    contain_pad_box,
    cover_crop_box,
    normalize_device,
    normalize_infographic_layout,
    normalize_platforms,
    parse_wxh,
)


NEW_TOOLS = {
    "adapt_asset_to_platforms",
    "generate_product_mockup",
    "generate_in_style",
    "design_infographic",
    "cutout_product_shot",
}

PRIORITY_TOOLS = {
    "edit_image",
    "save_creative_template",
    "list_creative_templates",
    "apply_creative_template",
    "generate_creative_concepts",
    "generate_creative_variations",
    "optimize_thumbnail",
    "campaign_creative_package",
    "note_winning_creative",
    "creative_performance",
    "analyze_competitor_visual",
}


def test_cover_crop_landscape_to_square():
    left, top, right, bottom = cover_crop_box(1600, 900, 1080, 1080)
    assert top == 0 and bottom == 900
    assert right - left == 900
    assert left == (1600 - 900) // 2


def test_cover_crop_portrait_to_landscape():
    left, top, right, bottom = cover_crop_box(1080, 1920, 1200, 628)
    assert left == 0 and right == 1080
    crop_h = right - left  # width
    assert bottom - top == pytest.approx(1080 / (1200 / 628), rel=0.02)


def test_parse_wxh():
    assert parse_wxh("1200x628") == (1200, 628)
    assert parse_wxh("nope") is None
    assert parse_wxh("0x10") is None


def test_normalize_platforms_aliases_and_default():
    assert normalize_platforms(None) == list(DEFAULT_ADAPT_PLATFORMS)
    assert normalize_platforms(["IG", "x", "stories"]) == [
        "instagram", "twitter", "instagram_story",
    ]
    assert "general" not in normalize_platforms(["general", "linkedin"])


def test_normalize_device_and_layout():
    assert normalize_device("phone") == "iphone"
    assert normalize_device("website") == "browser"
    assert normalize_infographic_layout("vs") == "comparison"
    assert normalize_infographic_layout("how_it_works") == "process"
    assert normalize_infographic_layout("nope") == "steps"


def test_contain_pad_landscape_to_square():
    x, y, w, h = contain_pad_box(1600, 900, 1080, 1080)
    assert x == 0
    assert w == 1080
    assert h == int(round(1080 * 900 / 1600))
    assert y == (1080 - h) // 2


def test_adapt_image_bytes_hits_exact_size():
    pytest.importorskip("PIL")
    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (1600, 900), (20, 80, 180)).save(buf, format="PNG")
    out = adapt_image_bytes(buf.getvalue(), 1080, 1080)
    result = Image.open(BytesIO(out))
    assert result.size == (1080, 1080)
    # Default contain must keep the full frame — letterbox, not a center slice.
    pad = result.getpixel((540, 8))
    mid = result.getpixel((540, 540))
    assert mid[2] > 100
    assert pad[2] < 40


def test_html_renderer_fits_type_before_screenshot():
    from app.services.content.html_render import FIT_TYPE_JS

    assert "scrollWidth" in FIT_TYPE_JS
    assert "transform" in FIT_TYPE_JS
    assert "fontSize" in FIT_TYPE_JS


def test_jordan_exposes_the_five_new_tools():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    names = {item["function"]["name"] for item in agent._extra_tools()}
    assert NEW_TOOLS <= names
    families = {n for tools in agent._capability_families().values() for n in tools[1]}
    assert NEW_TOOLS <= families


def test_jordan_exposes_priority_tools_and_keeps_decks_off_jordan():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    names = {item["function"]["name"] for item in agent._extra_tools()}
    assert PRIORITY_TOOLS <= names
    brief = agent._specialty_brief().lower()
    assert "presentation_specialist" in brief
    assert "slide decks" in brief
    families = agent._capability_families()
    assert "edit_image" in families["REWORK"][1]
    assert "save_creative_template" in families["TEMPLATE"][1]
    assert "analyze_competitor_visual" in families["LEARN"][1]


def test_social_graphic_with_logo_goes_straight_to_renderer(monkeypatch):
    agent = CreativeDesigner.__new__(CreativeDesigner)
    agent._brand_logo_path = lambda: "/tmp/logo.png"
    monkeypatch.setattr(
        "app.services.content.html_render.renderer_available", lambda: True,
    )
    payload, action = agent._before_dispatch(
        "generate_social_graphic", {"concept": "launch"},
    )
    assert payload["use_instead"] == "design_creative"
    assert action["deferred"] is True


def test_edit_image_refuses_vague_instruction():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    agent.company_id = "co-1"
    agent._assets = MagicMock()
    rec = {"id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "platform": "linkedin"}
    agent._assets.get_company_asset.return_value = rec
    agent._assets.resolve_asset_file.return_value = MagicMock()
    payload, _ = agent._edit_image({"asset_id": rec["id"], "instruction": "better"})
    assert "vague" in str(payload).lower() or "instruction" in str(payload).lower()


def test_variations_need_a_base():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    payload, _ = agent._generate_creative_variations({})
    assert "concept" in str(payload).lower() or "asset" in str(payload).lower()


def test_competitor_visual_needs_a_source():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    payload, _ = agent._analyze_competitor_visual({})
    assert "image_url" in str(payload).lower() or "asset" in str(payload).lower()


def test_json_blob_extracts_object_from_titled_memory():
    blob = CreativeDesigner._json_blob('Template launch: {"name": "launch", "kind": "ad"}')
    assert blob == {"name": "launch", "kind": "ad"}


def test_adapt_refuses_unknown_asset():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    agent.company_id = "co-1"
    agent._assets = MagicMock()
    agent._assets.get_company_asset.return_value = None
    payload, action = agent._adapt_asset_to_platforms({"asset_id": "missing-id"})
    assert payload.get("error") or action.get("type") == "error"
    assert "missing" in str(payload).lower() or "no asset" in str(payload).lower()


def test_style_lock_refuses_empty_concept():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    agent.company_id = "co-1"
    agent._assets = MagicMock()
    rec = {"id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "company_id": "co-1"}
    agent._assets.get_company_asset.return_value = rec
    agent._assets.resolve_asset_file.return_value = MagicMock()
    payload, _action = agent._generate_in_style({
        "reference_asset_id": rec["id"], "concept": "  ",
    })
    assert "concept" in str(payload).lower()


def test_infographic_refuses_invented_points():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    payload, _action = agent._design_infographic({"topic": "Our funnel", "points": []})
    assert "points" in str(payload).lower()
