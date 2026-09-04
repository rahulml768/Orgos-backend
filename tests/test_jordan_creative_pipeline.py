"""Jordan's Creative Director → resolver → composition → photo treatment → QA loop."""

from app.agents.marketing.creative_designer import CreativeDesigner
from app.services.content.creative_director import (
    ASSET_KINDS,
    PARAM_DIRECTIONS,
    default_composition_params,
    direct,
    heuristic_direct,
    heuristic_direction,
    normalize_brief,
)


def test_director_return_shape_is_exact():
    brief = heuristic_direct("7 agents. Each with a contract id and a price.")
    assert set(brief.keys()) == {
        "visual_idea", "asset_need", "direction", "composition_params",
    }
    assert brief["direction"] == "spotlight"
    assert brief["asset_need"]["kind"] in ASSET_KINDS
    for key in ("kind", "query", "url", "section_hint", "css_style", "ai_prompt"):
        assert key in brief["asset_need"]
    assert brief["composition_params"]["figure_scale"] in (
        "auto", "hero", "large", "compact")


def test_director_picks_spotlight_for_a_number():
    assert heuristic_direction("40% faster on-chain matching") == "spotlight"
    brief = heuristic_direct("40% faster on-chain matching")
    assert brief["direction"] == "spotlight"
    assert brief["composition_params"]
    assert brief["asset_need"]["kind"] == "none"


def test_director_picks_product_for_a_screenshot():
    assert heuristic_direction("Show the dashboard screenshot next to the headline") == "product"


def test_director_normalize_rejects_unknown_direction_and_stock():
    brief = normalize_brief({
        "visual_idea": "a stock beach photo",
        "direction": "cinematic",
        "asset_need": {"kind": "stock", "query": "beach"},
        "composition_params": {"figure_scale": "huge"},
    }, content="We just hired our fifth engineer")
    assert brief["direction"] in (
        "editorial", "spotlight", "product", "quote", "grid", "photo")
    assert brief["asset_need"]["kind"] != "stock"
    assert "unsplash" not in str(brief).lower()


def test_editorial_has_empty_composition_params():
    brief = heuristic_direct("A statement about how we price departments, not seats.")
    assert brief["direction"] == "editorial"
    assert brief["composition_params"] == {}
    assert "editorial" not in PARAM_DIRECTIONS


def test_direct_uses_llm_then_falls_back_to_valid_shape():
    called = {}

    def fake_llm(instruction, evidence="", max_tokens=800):
        called["yes"] = instruction
        return {
            "visual_idea": "The numeral 7 owns the left two thirds.",
            "asset_need": {"kind": "none", "query": ""},
            "direction": "spotlight",
            "composition_params": {
                "figure_scale": "hero", "figure_align": "left",
                "copy_place": "beside", "show_nodes": "yes",
            },
        }

    brief = direct("7 agents live today", llm_json=fake_llm)
    assert called["yes"]
    assert brief["direction"] == "spotlight"
    assert brief["composition_params"]["figure_scale"] == "hero"

    broken = direct("7 agents live today", llm_json=lambda *a, **k: {})
    assert set(broken.keys()) == {
        "visual_idea", "asset_need", "direction", "composition_params",
    }
    assert broken["direction"] == "spotlight"


def test_jordan_exposes_direct_creative_tool():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    names = {item["function"]["name"] for item in agent._extra_tools()}
    assert "direct_creative" in names
    families = {n for tools in agent._capability_families().values() for n in tools[1]}
    assert "direct_creative" in families


def test_direct_creative_tool_returns_the_contract(monkeypatch):
    agent = CreativeDesigner.__new__(CreativeDesigner)
    agent.ROLE = "creative_designer"
    agent._brand_palette = lambda: ["#6f35b2"]
    agent._load_brand_identity = lambda: {"voice": ["AI departments, not chatbots"]}
    agent._company_website = lambda: "https://zavorik.com"
    agent.llm_json = lambda *a, **k: {
        "visual_idea": "One figure, 7, then the words.",
        "asset_need": {"kind": "none"},
        "direction": "spotlight",
        "composition_params": {"figure_scale": "hero", "show_nodes": "yes"},
    }
    agent._err = lambda tool, msg: ({"error": msg}, {"type": "error"})

    payload, action = agent._direct_creative({
        "content": "7 agents. Each with a contract id, an endpoint and a price.",
        "platform": "linkedin",
    })
    assert payload["success"] is True
    assert payload["direction"] == "spotlight"
    assert payload["visual_idea"]
    assert payload["asset_need"]["kind"] == "none"
    assert payload["composition_params"]["figure_scale"] == "hero"
    assert action["type"] == "creative_directed"


def test_direct_creative_refuses_empty_content():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    agent.ROLE = "creative_designer"
    agent._err = lambda tool, msg: ({"error": msg}, {"type": "error", "tool": tool})
    payload, action = agent._direct_creative({})
    assert payload.get("error")
    assert action["tool"] == "direct_creative"


# ── 2. Asset resolver: order is code, not prose ───────────────────────────────

def test_resolve_order_is_code_and_excludes_stock():
    from app.services.content.asset_resolver import RESOLVE_ORDER

    assert RESOLVE_ORDER == ("existing_assets", "capture_site", "css_visual", "ai")
    assert "stock" not in RESOLVE_ORDER
    assert "unsplash" not in RESOLVE_ORDER


def test_resolver_stops_at_existing_and_never_calls_later_sources():
    from app.services.content.asset_resolver import resolve_asset

    calls: list[str] = []

    def existing(query):
        calls.append("existing_assets")
        return [{"id": "a1", "file_path": "/tmp/a.png", "prompt": query}]

    def boom(**_):
        calls.append("later")
        raise AssertionError("later source must not run")

    need = {"kind": "ai", "query": "dashboard", "url": "https://x.com",
            "section_hint": "", "css_style": "", "ai_prompt": "texture"}
    got = resolve_asset(
        need, find_existing=existing, capture_site=boom, make_css=boom, generate_ai=boom,
    )
    assert got["source"] == "existing_assets"
    assert got["tried"] == ["existing_assets"]
    assert "later" not in calls


def test_resolver_falls_through_to_css_before_ai():
    from app.services.content.asset_resolver import resolve_asset

    calls: list[str] = []

    def existing(query):
        calls.append("existing_assets")
        return []

    def capture(**_):
        calls.append("capture_site")
        return None

    def css(**_):
        calls.append("css_visual")
        return {"file_path": "/tmp/css.png", "asset_id": "css-1"}

    def ai(**_):
        calls.append("ai")
        return {"file_path": "/tmp/ai.png"}

    need = {"kind": "ai", "query": "glow", "url": "https://x.com",
            "section_hint": "", "css_style": "glow", "ai_prompt": "nebula"}
    got = resolve_asset(
        need, find_existing=existing, capture_site=capture, make_css=css, generate_ai=ai,
    )
    assert got["source"] == "css_visual"
    assert calls == ["existing_assets", "capture_site", "css_visual"]
    assert "ai" not in calls


def test_resolver_kind_none_fetches_nothing():
    from app.services.content.asset_resolver import resolve_asset

    got = resolve_asset(
        {"kind": "none", "query": "anything"},
        find_existing=lambda q: [{"id": "x", "file_path": "/tmp/x.png"}],
    )
    assert got["source"] == "none"
    assert got["path"] is None
    assert got["tried"] == []


def test_resolver_matches_capture_site_section_hint():
    from app.services.content.asset_resolver import match_section, resolve_asset

    sections = [
        {"label": "Pricing", "selector": "#pricing"},
        {"label": "Lifecycle", "selector": "section.life"},
    ]
    assert match_section("lifecycle strip", sections) == "section.life"
    assert match_section("", sections) is None

    calls: list[str | None] = []

    def capture(*, url, selector):
        calls.append(selector)
        if selector is None:
            return {"success": True, "file_path": "/tmp/full.png", "sections": sections}
        return {"success": True, "file_path": "/tmp/section.png", "selector": selector}

    got = resolve_asset(
        {"kind": "site_section", "query": "pricing", "url": "https://zavorik.com",
         "section_hint": "Pricing"},
        find_existing=lambda q: [],
        capture_site=capture,
        make_css=lambda **k: None,
        generate_ai=lambda **k: None,
    )
    assert got["source"] == "capture_site"
    assert calls == [None, "#pricing"]
    assert got["path"] == "/tmp/section.png"


def test_jordan_exposes_resolve_creative_asset_tool():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    names = {item["function"]["name"] for item in agent._extra_tools()}
    assert "resolve_creative_asset" in names
    assert "direct_creative" in names


# ── 3. Spotlight / photo composition params ───────────────────────────────────

def test_spotlight_params_change_html():
    from app.services.content.art_directions import build

    default = build("spotlight", headline="7 Agents\nOn-chain", subline="Each priced.")
    custom = build(
        "spotlight",
        headline="7 Agents\nOn-chain",
        subline="Each priced.",
        composition_params={
            "figure_scale": "compact",
            "figure_align": "center",
            "copy_place": "below",
            "show_nodes": "yes",
        },
    )
    assert 'class="hero figure-center copy-below"' in custom
    assert "font-size:170px" in custom
    assert 'class="hero figure-center' not in default
    assert 'class="hero copy-below"' not in default
    assert "font-size:340px" in default


def test_photo_params_change_anchor_and_crop():
    from app.services.content.art_directions import build

    html = build(
        "photo",
        headline="On-chain agents",
        composition_params={
            "text_anchor": "right",
            "overlay": "band",
            "crop": "contain",
        },
    )
    assert "object-fit:contain" in html
    assert "right:62px" in html
    assert "width:42%" in html
    assert "linear-gradient(90deg" in html


def test_editorial_ignores_composition_params():
    from app.services.content.art_directions import build

    html = build(
        "editorial",
        headline="We price departments",
        composition_params={"figure_scale": "hero", "text_anchor": "right"},
    )
    assert "figure-center" not in html
    assert "object-fit:contain" not in html


# ── 4. Photo treatment: focal-point + text-safe region ────────────────────────

def test_image_is_light_is_bool_and_carries_focal_and_safe_region(tmp_path):
    from PIL import Image
    from app.services.content.art_directions import analyze_photo, image_is_light

    img = Image.new("RGB", (1200, 628), (240, 236, 228))
    for x in range(0, 400):
        for y in range(60, 520):
            img.putpixel((x, y), (18 + (x % 35), 16, 28 + (y % 40)))
    path = tmp_path / "focal_left.png"
    img.save(path)

    t = image_is_light(str(path))
    assert bool(t) is True  # cream lower band is light
    assert t.focal_point[0] < 0.5
    x, y, w, h = t.text_safe
    assert 0 <= x < 1 and 0 <= y < 1
    assert w > 0.2 and h > 0.2
    assert t.text_anchor in ("bottom-left", "bottom-right", "left", "right")
    # Same object from analyze_photo
    t2 = analyze_photo(str(path))
    assert t2.focal_point[0] < 0.5


def test_photo_html_uses_focal_object_position_and_safe_box(tmp_path):
    from app.services.content.art_directions import PhotoTreatment, build

    t = PhotoTreatment(
        is_light=False, focal_x=0.22, focal_y=0.40,
        text_safe=(0.52, 0.48, 0.42, 0.38), text_anchor="right",
    )
    html = build(
        "photo",
        headline="Quiet type on the right",
        composition_params={"text_anchor": "auto", "overlay": "scrim", "crop": "cover"},
        photo_treatment=t,
    )
    assert "object-position:22.0% 40.0%" in html
    assert "left:52.0%" in html
    assert "width:42.0%" in html


# ── 5. design_qa: fail → one re-render → ship ─────────────────────────────────

def test_qa_loop_rerenders_once_then_ships():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    calls = {"n": 0}

    def inspect(asset_id, platform=""):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"pass": False, "failed_checks": ["legible"], "fix_hint": "heavier overlay"}
        return {"pass": True, "failed_checks": [], "fix_hint": ""}

    hints: list = []

    def render_once(hint):
        hints.append(hint)
        return {"success": True, "asset_id": f"id-{len(hints)}"}

    out = agent._qa_rerender_loop(
        render_once=render_once, inspect=inspect, platform="linkedin",
    )
    assert out["rerendered"] is True
    assert out["qa_attempts"] == 2
    assert calls["n"] == 2
    assert hints == [None, "heavier overlay"]
    assert out["out"]["asset_id"] == "id-2"
    assert out["qa"]["pass"] is True


def test_qa_loop_does_not_loop_forever_on_repeat_fail():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    n = {"renders": 0}

    def inspect(asset_id, platform=""):
        return {"pass": False, "failed_checks": ["vision"], "fix_hint": "still bad"}

    def render_once(hint):
        n["renders"] += 1
        return {"success": True, "asset_id": f"id-{n['renders']}"}

    out = agent._qa_rerender_loop(render_once=render_once, inspect=inspect)
    assert n["renders"] == 2
    assert out["rerendered"] is True
    assert out["qa_attempts"] == 2
    assert out["qa"]["pass"] is False  # second still failed, but we ship it


def test_qa_loop_ships_first_pass_without_rerender():
    agent = CreativeDesigner.__new__(CreativeDesigner)

    def inspect(asset_id, platform=""):
        return {"pass": True, "failed_checks": []}

    out = agent._qa_rerender_loop(
        render_once=lambda hint: {"success": True, "asset_id": "only"},
        inspect=inspect,
    )
    assert out["rerendered"] is False
    assert out["qa_attempts"] == 1
    assert out["out"]["asset_id"] == "only"


def test_apply_qa_fix_heavier_overlay_and_quieter_spotlight():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    p = agent._apply_qa_fix(
        {"figure_scale": "hero", "show_nodes": "yes"},
        "type is not legible and the frame is cluttered",
    )
    assert p["overlay"] == "band"
    assert p["text_anchor"] == "bottom-left"
    assert p["figure_scale"] == "compact"
    assert p["show_nodes"] == "no"


def test_inspect_design_passes_a_real_png_without_vision(tmp_path):
    from PIL import Image

    agent = CreativeDesigner.__new__(CreativeDesigner)
    agent.company_id = "co-1"
    path = tmp_path / "ok.png"
    Image.new("RGB", (1200, 628), (20, 18, 28)).save(path)
    qa = agent._inspect_design("", file_path=str(path), intended_platform="", vision=False)
    assert qa["pass"] is True
    assert qa["failed_checks"] == []

