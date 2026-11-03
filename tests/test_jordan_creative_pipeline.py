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


def test_resolver_gives_ai_the_frame_when_ai_is_what_was_asked_for():
    """`ai` means a made picture, not a gradient that got there first.

    css_visual is ahead of ai in the default order because it is free and usually
    enough. When the Director has asked for a picture and written the prompt for it,
    arriving at a CSS wash answers a different question - so ai goes first, and css
    stays behind it for when generation fails.
    """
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
    assert got["source"] == "ai"
    assert calls == ["existing_assets", "ai"]
    # A screenshot is a claim, not a fallback: nobody asked for one here.
    assert "capture_site" not in calls


def test_resolver_falls_back_to_css_when_generation_fails():
    from app.services.content.asset_resolver import resolve_asset

    def existing(query):
        return []

    def css(**_):
        return {"file_path": "/tmp/css.png", "asset_id": "css-1"}

    def ai(**_):
        return None

    got = resolve_asset(
        {"kind": "ai", "query": "glow", "css_style": "glow", "ai_prompt": "nebula"},
        find_existing=existing, capture_site=lambda **_: None, make_css=css,
        generate_ai=ai,
    )
    assert got["source"] == "css_visual"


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
        {"kind": "site_section", "query": "pricing", "url": "https://agentra.live",
         "section_hint": "Pricing"},
        find_existing=lambda q: [],
        capture_site=capture,
        make_css=lambda **k: None,
        generate_ai=lambda **k: None,
    )
    assert got["source"] == "capture_site"
    assert calls == [None, "#pricing"]
    assert got["path"] == "/tmp/section.png"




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
            return {"pass": False, "failed_checks": ["vision"], "retryable": True,
                    "fix": {"legible": False}}
        return {"pass": True, "failed_checks": [], "retryable": False, "fix": {}}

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
    assert hints == [None, {"legible": False}]
    assert out["out"]["asset_id"] == "id-2"
    assert out["qa"]["pass"] is True


def test_qa_loop_does_not_loop_forever_on_repeat_fail():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    n = {"renders": 0}

    def inspect(asset_id, platform=""):
        return {"pass": False, "failed_checks": ["vision"], "retryable": True,
                "fix": {"balanced": False}}

    def render_once(hint):
        n["renders"] += 1
        return {"success": True, "asset_id": f"id-{n['renders']}"}

    out = agent._qa_rerender_loop(render_once=render_once, inspect=inspect)
    assert n["renders"] == 2
    assert out["rerendered"] is True
    assert out["qa_attempts"] == 2
    assert out["qa"]["pass"] is False  # second still failed, but we ship it


def test_qa_loop_does_not_rerender_what_a_rerender_cannot_fix():
    """A geometry fail re-rendered to the identical file and cost a second vision call."""
    agent = CreativeDesigner.__new__(CreativeDesigner)
    n = {"renders": 0}

    def inspect(asset_id, platform=""):
        return {"pass": False, "failed_checks": ["aspect"], "retryable": False,
                "fix": {}, "fix_hint": "re-render at the intended platform aspect"}

    def render_once(hint):
        n["renders"] += 1
        return {"success": True, "asset_id": f"id-{n['renders']}"}

    out = agent._qa_rerender_loop(render_once=render_once, inspect=inspect)
    assert n["renders"] == 1
    assert out["rerendered"] is False
    assert out["qa_attempts"] == 1
    assert out["qa"]["pass"] is False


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


def test_apply_qa_fix_reads_the_flags_not_the_prose():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    p = agent._apply_qa_fix(
        {"figure_scale": "hero", "show_nodes": "yes"},
        {"legible": False, "balanced": False},
    )
    assert p["overlay"] == "band"
    assert p["text_anchor"] == "bottom-left"
    assert p["figure_scale"] == "compact"
    assert p["show_nodes"] == "no"


def test_apply_qa_fix_leaves_params_alone_when_vision_was_happy():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    before = {"figure_scale": "hero", "show_nodes": "yes"}
    assert agent._apply_qa_fix(before, {"legible": True, "balanced": True}) == before
    # Prose is no longer a fix instruction; it must not move anything either.
    assert agent._apply_qa_fix(before, "type is not legible and cluttered") == before



def test_inspect_design_passes_a_real_png_without_vision(tmp_path):
    from PIL import Image

    agent = CreativeDesigner.__new__(CreativeDesigner)
    agent.company_id = "co-1"
    path = tmp_path / "ok.png"
    Image.new("RGB", (1200, 628), (20, 18, 28)).save(path)
    qa = agent._inspect_design("", file_path=str(path), intended_platform="", vision=False)
    assert qa["pass"] is True
    assert qa["failed_checks"] == []


def test_social_qa_rejects_generic_ai_scene_without_pointless_layout_retry(
        tmp_path, monkeypatch):
    from PIL import Image

    agent = CreativeDesigner.__new__(CreativeDesigner)
    agent.company_id = "co-1"
    agent._load_brand_identity = lambda: None
    path = tmp_path / "generic.png"
    Image.new("RGB", (1200, 628), (20, 18, 28)).save(path)
    monkeypatch.setattr("app.core.gemini_client.gemini_is_resting", lambda: False)
    monkeypatch.setattr(
        "app.core.vision.describe_image",
        lambda *_: ('{"pass": true, "legible": true, "balanced": true, '
                   '"social_ready": false, "issues": ["generic glowing shapes"]}'),
    )

    qa = agent._inspect_design("", file_path=str(path),
                               intended_platform="linkedin")
    assert qa["pass"] is False
    assert "vision" in qa["failed_checks"]
    assert qa["retryable"] is False
    assert "generic glowing shapes" in qa["vision_review"]


def test_platform_fit_compares_ratios_not_their_notation(tmp_path):
    """The bug this covers: 1200x628 reduces to 300:157 and the label reads 1.91:1.

    String equality between those two is never true, so every LinkedIn creative - the
    default platform - failed QA and forced a second identical render. Nothing exercised
    _inspect_design with a real platform, which is exactly where it lived.
    """
    from PIL import Image

    agent = CreativeDesigner.__new__(CreativeDesigner)
    agent.company_id = "co-1"
    path = tmp_path / "linkedin.png"
    Image.new("RGB", (1200, 628), (20, 18, 28)).save(path)

    for platform in ("linkedin", "facebook", "blog_header"):
        qa = agent._inspect_design(
            "", file_path=str(path), intended_platform=platform, vision=False)
        assert qa["pass"] is True, (platform, qa["findings"])
        assert "aspect" not in qa["failed_checks"]

    # And it still says no when the shape is genuinely wrong.
    for platform in ("instagram", "twitter"):
        qa = agent._inspect_design(
            "", file_path=str(path), intended_platform=platform, vision=False)
        assert qa["failed_checks"] == ["aspect"]
        assert qa["retryable"] is False


def test_art_direction_is_optional_so_the_director_decides():
    agent = CreativeDesigner.__new__(CreativeDesigner)
    spec = next(t["function"] for t in agent._extra_tools()
                if t["function"]["name"] == "design_creative")
    assert spec["parameters"]["required"] == ["headline"]
    assert "art_direction" in spec["parameters"]["properties"]


def test_brief_asks_for_no_picture_when_the_direction_cannot_place_one():
    """A spotlight brief came back asking for a site_section, and the resolver drove a
    real browser to fetch it - for a direction whose HTML never reads screenshot_path.

    The list of directions that cannot place one has since shrunk: `editorial` and
    `spotlight` were given a picture half, because with only the two picture-led
    directions able to hold one, every post was either a full-bleed photograph or type on
    flat colour and there was nothing in between. The guard is unchanged and still worth
    having - `quote` and `grid` read no file, and fetching one for them costs a browser
    launch or an image fee for nothing.
    """
    from app.services.content.art_directions import DIRECTIONS_WITH_PICTURE
    from app.services.content.creative_director import normalize_brief

    for direction in ("quote", "grid"):
        assert direction not in DIRECTIONS_WITH_PICTURE
        brief = normalize_brief(
            {"direction": direction,
             "visual_idea": "x",
             "asset_need": {"kind": "site_section", "query": "hero", "url": "https://a.co"}},
            content="7 agents now live")
        assert brief["asset_need"]["kind"] == "none", direction
        assert brief["asset_need"]["url"] == ""

    for direction in DIRECTIONS_WITH_PICTURE:
        brief = normalize_brief(
            {"direction": direction,
             "visual_idea": "x",
             "asset_need": {"kind": "site_section", "query": "hero"}},
            content="the dashboard")
        assert brief["asset_need"]["kind"] == "site_section", direction


def test_founder_asking_for_a_picture_beats_a_pictureless_direction():
    """The live failure: "a real picture behind the words, not a flat colour" produced
    type on a cream ground, because the Director read only the headline, chose editorial,
    and editorial cannot hold a picture."""
    from app.services.content.creative_director import normalize_brief

    brief = normalize_brief(
        {"direction": "editorial",
         "visual_idea": "hire a department",
         "asset_need": {"kind": "none", "founder_asked": "picture"}},
        content="Hire an AI department, not another headcount")
    assert brief["direction"] == "photo"
    assert brief["asset_need"]["kind"] != "none"

    made = normalize_brief(
        {"direction": "editorial",
         "visual_idea": "x",
         "asset_need": {"kind": "none", "founder_asked": "generated_picture"}},
        content="Hire an AI department")
    assert made["direction"] == "photo"
    assert made["asset_need"]["kind"] == "ai"


def test_founder_saying_no_picture_is_obeyed_too():
    from app.services.content.creative_director import normalize_brief

    brief = normalize_brief(
        {"direction": "photo",
         "visual_idea": "x",
         "asset_need": {"kind": "site_section", "founder_asked": "no_picture"}},
        content="A statement post")
    assert brief["asset_need"]["kind"] == "none"


def test_silence_from_the_founder_leaves_the_director_alone():
    """No claim about the founder means the direction is left exactly as chosen.

    Asserted on `quote`, which has no picture half - on a direction that does have one,
    "kind stays" and "kind is stripped" both look like silence being honoured, and the
    test would pass whatever the code did.
    """
    from app.services.content.creative_director import normalize_brief

    brief = normalize_brief(
        {"direction": "quote",
         "visual_idea": "x",
         "asset_need": {"kind": "site_section"}},
        content="7 agents now live")
    assert brief["direction"] == "quote"
    assert brief["asset_need"]["kind"] == "none"
    assert brief["asset_need"]["founder_asked"] == ""


def test_a_picture_claim_needs_the_founder_words_behind_it():
    """`founder_asked` decides the layout in code, and it was answered from an internal
    sub-task: handed "make a branded image for the LinkedIn post", eight briefs out of
    eight claimed the founder wanted a picture, every direction collapsed to `photo`, and
    a set of posts came back as one photograph each. So the claim has to cite the founder,
    and the citation is checked against what they actually wrote."""
    from app.services.content.creative_director import _drop_unfounded_claim

    asked_for_a_graphic = "make a branded image for the LinkedIn post"
    raw = {"direction": "editorial",
           "asset_need": {"kind": "ai", "founder_asked": "picture",
                          "founder_words": ""}}
    _drop_unfounded_claim(raw, asked_for_a_graphic, None)
    assert raw["asset_need"]["founder_asked"] == ""

    # Words that are not in the request are not a quote, however plausible they read.
    invented = {"direction": "editorial",
                "asset_need": {"kind": "ai", "founder_asked": "picture",
                               "founder_words": "a real photograph behind the words"}}
    _drop_unfounded_claim(invented, asked_for_a_graphic, None)
    assert invented["asset_need"]["founder_asked"] == ""

    # A founder who described the frame keeps their instruction. The second gate is an
    # LLM call and is not exercised here - passing None would raise, and the point of
    # this case is that a true citation reaches it rather than being dropped first.
    from app.services.content.creative_director import _quote_is_theirs
    described = "shoot it like a packed launch night, confetti, a violet skyline"
    assert _quote_is_theirs("a packed launch night, confetti", described)
    assert _quote_is_theirs(described, described), "the whole request is a fair quote"


def test_resolver_pinned_to_ai_does_not_go_shopping_first():
    """Told to MAKE the picture, walking to existing assets or a site capture first is
    disobedience. Without the pin the documented order is untouched."""
    from app.services.content.asset_resolver import RESOLVE_ORDER, resolve_asset

    calls = []

    def find_existing(query):
        calls.append("existing")
        return [{"id": "a1", "file_path": __file__}]

    def generate_ai(*, prompt, width, height):
        calls.append("ai")
        return {"asset_id": "made", "file_path": __file__}

    need = {"kind": "ai", "ai_prompt": "haze", "query": "haze"}
    got = resolve_asset(dict(need), find_existing=find_existing,
                        generate_ai=generate_ai, only="ai")
    assert got["source"] == "ai"
    assert calls == ["ai"]          # never went looking

    # Without the pin the documented order still wins - a library hit beats generating.
    calls.clear()
    got = resolve_asset(dict(need), find_existing=find_existing, generate_ai=generate_ai)
    assert got["source"] == "existing_assets"
    assert calls == ["existing"]
    assert RESOLVE_ORDER[0] == "existing_assets"


def test_only_ai_falls_to_css_when_the_generator_returns_nothing():
    """Live hang: only=ai + 0G refused left the walk empty, no card, chat timed out."""
    from app.services.content.asset_resolver import resolve_asset

    calls = []

    def generate_ai(*, prompt, width, height):
        calls.append("ai")
        return None

    def make_css(*, style, width, height, palette):
        calls.append("css")
        return {"asset_id": "css1", "file_path": __file__}

    got = resolve_asset(
        {"kind": "ai", "ai_prompt": "haze", "query": "haze"},
        generate_ai=generate_ai, make_css=make_css, only="ai",
    )
    assert got["source"] == "css_visual"
    assert calls == ["ai", "css"]


def test_the_agents_own_argument_does_not_beat_the_founder(monkeypatch):
    """The live failure after the first fix: the brief correctly said photo/ai, and the
    piece still rendered editorial, because Jordan passed art_direction="editorial" and
    the tool argument won. The rule has to bind the direction actually rendered."""
    from app.services.content.art_directions import DIRECTIONS_WITH_PICTURE

    agent = CreativeDesigner.__new__(CreativeDesigner)
    agent.ROLE = "creative_designer"
    agent.company_id = "co-1"
    monkeypatch.setattr(CreativeDesigner, "_dept_id", property(lambda self: None))
    agent._told_to_ground_headline = True          # skip the copy gate
    agent._brand_logo_path = lambda: __file__
    agent._brand_palette = lambda: ["#6f35b2"]
    agent._copy_reads_generic = lambda h, sub="": None
    agent._creative_brief = lambda args: {
        "visual_idea": "x",
        "direction": "photo",
        "composition_params": {},
        "asset_need": {"kind": "ai", "founder_asked": "generated_picture",
                       "ai_prompt": "haze", "query": "haze"},
    }
    seen = {}

    def fake_resolve(need, *, width, height, platform, only="", style_ref=""):
        seen["only"] = only
        return {"path": None, "source": "ai"}

    agent._resolve_need = fake_resolve

    def fake_render(_company_id, **kw):
        seen["direction"] = kw["direction"]
        return {"success": True, "asset_id": "a1", "direction": kw["direction"],
                "file_path": __file__, "width": 1200, "height": 628}

    agent._assets = type("S", (), {"render_art_direction": staticmethod(fake_render)})()
    agent._inspect_design = lambda *a, **k: {"pass": True, "failed_checks": [],
                                             "retryable": False, "fix": {}}
    agent._record_asset = lambda **kw: None

    agent._design_creative({"headline": "Hire an AI department",
                            "art_direction": "editorial",   # the agent's own guess
                            "platform": "linkedin"})
    assert seen["direction"] == "photo", "the founder asked for a picture"
    assert seen["direction"] in DIRECTIONS_WITH_PICTURE
    assert seen["only"] == "ai", "told to make it, it must not go shopping first"

