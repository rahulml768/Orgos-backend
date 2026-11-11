"""Channel differentiation and designer handoff with no external calls."""

from copy import deepcopy

import pytest

from app.agents.marketing.content_base import ContentBaseAgent
from app.agents.marketing.creative_designer import CreativeDesigner
from app.services.content.social_channel_strategy import (
    canonical_platform, channel_brief, duplicate_channel_posts,
)


@pytest.mark.parametrize("alias,expected", [
    ("X", "twitter"), ("Twitter (X)", "twitter"), ("IG", "instagram"),
    ("LinkedIn", "linkedin"), ("FB", "facebook"),
])
def test_channel_aliases(alias, expected):
    assert canonical_platform(alias) == expected


def test_channel_briefs_differentiate_intent_without_inventing_demographics():
    instagram = channel_brief(["IG"])
    linkedin = channel_brief(["LinkedIn"])
    twitter = channel_brief(["X"])
    assert "picture/carousel" in instagram and "business implication" not in instagram
    assert "business implication" in linkedin and "picture/carousel" not in linkedin
    assert "self-contained observation" in twitter
    assert "not measured audience" in twitter
    assert "limitation" in instagram


def repeated_posts():
    caption = "A clear handoff gives the next person a decision they can act on."
    return [{"platform": "linkedin", "copy": caption, "asset_id": "li-image"},
            {"platform": "Instagram", "copy": caption + " #teams",
             "asset_id": "ig-image", "scheduled_at": "2026-10-01"}]


def test_hashtag_changes_do_not_disguise_identical_captions():
    assert duplicate_channel_posts(repeated_posts()) == [1]
    same_channel = repeated_posts()
    same_channel[1]["platform"] = "LinkedIn"
    assert duplicate_channel_posts(same_channel) == []


def test_rewrite_cannot_change_channel_assets_or_schedule():
    agent = ContentBaseAgent.__new__(ContentBaseAgent)
    posts = repeated_posts()
    original = deepcopy(posts)
    agent._llm_json_ctx = lambda *a, **kw: {"posts": [
        {"index": 0, "copy": "Do not change the original"},
        {"index": True, "copy": "Booleans are not indices"},
        {"index": 1, "copy": "Save this handoff checklist for your next team review.",
         "platform": "twitter", "asset_id": "wrong", "scheduled_at": "wrong"},
        {"index": 1, "copy": "Do not overwrite twice"},
    ]}
    result = agent.differentiate_social_posts(posts)
    assert posts == original
    assert result[0] == original[0]
    assert result[1]["copy"].startswith("Save this")
    for key in ("platform", "asset_id", "scheduled_at"):
        assert result[1][key] == original[1][key]
    assert duplicate_channel_posts(result) == []


@pytest.mark.parametrize("response", [None, [], "bad", {"posts": 12}, {"posts": [None]}])
def test_malformed_rewrite_preserves_posts(response):
    agent = ContentBaseAgent.__new__(ContentBaseAgent)
    agent._llm_json_ctx = lambda *a, **kw: response
    posts = repeated_posts()
    assert agent.differentiate_social_posts(posts) == posts


def test_blank_missing_channel_recovered_once_and_unrequested_output_ignored():
    agent = ContentBaseAgent.__new__(ContentBaseAgent)
    agent._llm_json_ctx = lambda *a, **kw: {"posts": [
        {"platform": "facebook", "copy": "Unrequested"},
        {"platform": "X", "copy": 42},
        {"platform": "X", "copy": "One useful idea."},
        {"platform": "twitter", "copy": "Duplicate retry."},
    ]}
    linkedin = {"platform": "LinkedIn", "copy": "A working team needs clear handoffs."}
    result = agent.ensure_social_platforms([linkedin, {"platform": "X", "copy": ""}],
                                           ["linkedin", "twitter"])
    assert result == [linkedin, {"platform": "Twitter", "copy": "One useful idea."}]


def test_composition_fallback_reads_product_limits_and_channel_before_design(monkeypatch):
    agent = CreativeDesigner.__new__(CreativeDesigner)
    agent._task = "Explain the handoff problem for small teams"
    agent._load_brand_identity = lambda: {}
    agent._company_website = lambda: "https://example.com"
    agent._brand_surface = lambda: {}
    agent._brand_palette = lambda: []
    agent._dated_figures = lambda: []
    agent._stands_for = lambda: "Useful team software"
    agent._product_understanding_block = lambda: "Requires a connected account; for small teams"
    captured = {}
    def direct(content, **kwargs):
        captured.update(kwargs)
        return {"visual_idea": "A clear handoff"}
    monkeypatch.setattr("app.services.content.creative_director.direct", direct)
    agent._creative_brief({"headline": "Make handoffs clear", "platform": "IG"})
    assert "Requires a connected account" in captured["stands_for"]
    assert "picture/carousel" in captured["stands_for"]
    assert captured["request"] == agent._task


def test_canvas_brief_carries_channel_and_founder_request_before_generation(monkeypatch):
    from types import SimpleNamespace
    from app.services.content import canvas_designer as canvas
    prompts = []
    def llm(prompt, **kwargs):
        prompts.append(prompt)
        return {"texts": ["Clear handoffs"], "layout": "A readable checklist"}
    agent = SimpleNamespace(company_id="company", _brand_logo_path=lambda: "unused-logo.png",
                            _llm_json_ctx=llm)
    monkeypatch.setattr("app.core.config.GEMINI_API_KEY", "test-only")
    monkeypatch.setattr(canvas, "site_section_labels", lambda a: [])
    monkeypatch.setattr(canvas, "_taste", lambda cid: "")
    # Stop before any image/API/file work; this test inspects the brief itself.
    monkeypatch.setattr(canvas, "_site_references", lambda *a: ([], ""))
    assert canvas.design(agent, headline="Clear handoffs", content="One next step",
                         platform="IG", request="For small teams with little time") == {}
    assert "picture/carousel" in prompts[0]
    assert "For small teams with little time" in prompts[0]
    assert "POST THIS IS FOR (instagram)" in prompts[0]


@pytest.mark.parametrize("role", ["quinn", "jordan"])
def test_both_agents_receive_product_understanding_in_grounded_calls(role):
    from types import SimpleNamespace
    from app.agents.marketing.social_media_manager import SocialMediaManager
    cls = SocialMediaManager if role == "quinn" else CreativeDesigner
    agent = cls.__new__(cls)
    agent.company_id = "company"
    # Built without __init__, so it has no node: no department, hence no Marketing
    # foundation to read (that block is covered on its own).
    agent.node = {"role": role, "department_id": None}
    agent._task = "Make a useful product post"
    agent._task_targets_foreign_site = lambda: False
    agent._research_handoff_from_task = lambda: ""
    agent._company_profile_line = lambda: "Our product"
    agent._product_understanding_block = lambda: "BUYER: small teams. LIMIT: account access required."
    agent._sender_identity = lambda: ""
    agent._extra_llm_context = lambda query: ""
    agent._memory = SimpleNamespace(search=lambda *a, **kw: [])
    contexts = []
    agent.llm_json = lambda instruction, evidence, **kw: contexts.append(evidence) or {}
    agent._llm_json_ctx("Write or design", critique_copy=False)
    assert "BUYER: small teams" in contexts[0]
    assert "LIMIT: account access required" in contexts[0]
