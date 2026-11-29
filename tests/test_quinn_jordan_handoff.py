"""Quinn must only attach Jordan's approved image to its matching post."""

from types import SimpleNamespace

import pytest

from app.agents.marketing.social_media_manager import SocialMediaManager


def quinn():
    agent = SocialMediaManager.__new__(SocialMediaManager)
    agent.company_id = "company-1"
    agent._task = "Create a LinkedIn and Instagram launch post"
    agent.node = {"name": "Quinn", "department_id": "marketing"}
    agent._generated_assets = []
    agent._company_website = lambda: "https://example.com"
    return agent


def designer_result(monkeypatch, result):
    from app.repositories.agent_repository import AgentRepository

    designer = SimpleNamespace(briefs=[])

    def design(brief):
        designer.briefs.append(brief)
        return result, {}

    designer._design_creative = design
    monkeypatch.setattr(AgentRepository, "get_all_by_company", lambda *_: [
        {"id": "jordan", "name": "Jordan", "role": "creative_designer"}])
    monkeypatch.setattr("app.agents.registry.agent_for", lambda *_: designer)
    return designer


def test_failed_jordan_qa_never_attaches_to_quinn_post(monkeypatch):
    agent = quinn()
    posts = [{"platform": "linkedin", "copy": "Launch today"}]
    agent._posts_this_turn = posts
    agent._preview_this_turn = [dict(posts[0])]
    designer_result(monkeypatch, {
        "success": True, "asset_id": "bad-image", "qa_pass": False,
        "qa_issues": "generic glowing shapes"})

    result, action = agent._request_image({"headline": "Launch today", "platform": "linkedin"})
    assert action["type"] == "error"
    assert "generic glowing shapes" in result["error"]
    assert not agent._generated_assets
    assert "asset_id" not in posts[0]


def test_late_jordan_image_updates_matching_preview_and_saved_draft(monkeypatch):
    class Table:
        def __init__(self):
            self.inserted = []
            self.updated = []
            self.filters = []

        def insert(self, row):
            self.inserted.append(row)
            self.data = [{"id": f"draft-{len(self.inserted)}"}]
            return self

        def update(self, row):
            self.updated.append(row)
            self.data = []
            return self

        def eq(self, key, value):
            self.filters.append((key, value))
            return self

        def execute(self):
            return self

    table = Table()
    monkeypatch.setattr("app.db.client.supabase", SimpleNamespace(table=lambda _: table))
    agent = quinn()
    posts = [
        {"platform": "instagram", "copy": "Instagram launch caption"},
        {"platform": "linkedin", "copy": "LinkedIn launch caption"},
    ]
    agent._store_drafts("Launch", posts)
    agent._posts_this_turn = posts
    agent._preview_this_turn = [dict(p) for p in posts]
    designer = designer_result(monkeypatch, {
        "success": True, "asset_id": "linkedin-image", "qa_pass": True,
        "art_direction": "editorial"})

    result, action = agent._request_image({"headline": "Launch", "platform": "linkedin"})
    assert result["asset_id"] == "linkedin-image"
    assert designer.briefs[0]["content"] == "LinkedIn launch caption"
    assert action["asset_id"] == "linkedin-image"
    assert "asset_id" not in posts[0]
    assert "asset_id" not in agent._preview_this_turn[0]
    assert posts[1]["asset_id"] == "linkedin-image"
    assert agent._preview_this_turn[1]["asset_id"] == "linkedin-image"
    assert table.updated == [{"metadata": {"asset_id": "linkedin-image"}}]
    assert ("id", "draft-2") in table.filters


def test_two_images_for_one_platform_are_not_reused_or_cross_assigned(monkeypatch):
    agent = quinn()
    agent._generated_assets = [
        {"asset_id": "li-1", "platform": "linkedin"},
        {"asset_id": "li-2", "platform": "linkedin"},
    ]
    assets = agent._handoff_assets()
    assert assets["linkedin"] == ["li-1", "li-2"]
    assert assets.get("_spare") is None

    posts = [{"platform": "linkedin", "copy": "First LinkedIn post"},
             {"platform": "instagram", "copy": "Instagram post"},
             {"platform": "linkedin", "copy": "Second LinkedIn post"}]
    saved = []

    class Table:
        def insert(self, row):
            saved.append(row)
            return self

        def execute(self):
            return SimpleNamespace(data=[])

    monkeypatch.setattr("app.db.client.supabase", SimpleNamespace(table=lambda _: Table()))
    agent._store_drafts("Launch", posts)
    assert [p.get("asset_id") for p in posts] == ["li-1", None, "li-2"]
    assert [p["metadata"].get("asset_id") for p in saved] == ["li-1", None, "li-2"]
    agent._posts_this_turn = posts
    agent._preview_this_turn = [dict(p) for p in posts]
    agent._record_asset_from_designer("li-3", "linkedin")
    assert posts[0]["asset_id"] == "li-1"
    assert "asset_id" not in posts[1]
    assert posts[2]["asset_id"] == "li-2"


@pytest.mark.parametrize("task", [
    "Write a text-only LinkedIn post", "Instagram caption only", "3 posts, no images",
])
def test_text_only_never_calls_the_designer_or_headline_model(monkeypatch, task):
    agent = quinn()
    agent._task = task
    agent._llm_json_ctx = lambda *a, **kw: pytest.fail("No headline is needed")
    monkeypatch.setattr("app.agents.registry.agent_for", lambda *a:
                        pytest.fail("No designer should run"))
    assert not agent._picture_for_the_set("Launch", [{"platform": "linkedin", "copy": "Launch"}])
    result, _ = agent._request_image({"headline": "Launch", "platform": "linkedin"})
    assert "No more images" in result["error"]


def test_malformed_designer_response_does_not_crash_or_consume_image_count(monkeypatch):
    agent = quinn()
    designer_result(monkeypatch, "invalid result")
    result, action = agent._request_image({"headline": "Launch", "platform": "linkedin"})
    assert action["type"] == "error"
    assert "waiting for its image" in result["error"]
    assert getattr(agent, "_images_requested_this_turn", 0) == 0


def test_failed_image_can_be_retried_and_successful_image_uses_the_count(monkeypatch):
    agent = quinn()
    agent._task = "3 posts, 1 with image and 2 with no images"
    designer_result(monkeypatch, {"success": True, "qa_pass": False, "asset_id": "bad"})
    result, _ = agent._request_image({"headline": "Launch", "platform": "linkedin"})
    assert result.get("error")
    designer = designer_result(monkeypatch, {"success": True, "qa_pass": True, "asset_id": "good"})
    result, _ = agent._request_image({"headline": "Launch", "platform": "linkedin"})
    assert result["success"]
    result, _ = agent._request_image({"headline": "Another", "platform": "instagram"})
    assert "No more images" in result["error"]
    assert len(designer.briefs) == 1


def test_automatic_image_prioritises_instagram_and_uses_its_exact_copy():
    agent = quinn()
    agent._task = "3 posts, 1 with image and 2 with no images"
    agent._llm_json_ctx = lambda *a, **kw: {
        "line1": "Handoffs made clear", "line2": "", "subline": "One place to review"}
    briefs = []
    agent._request_image = lambda brief: briefs.append(brief) or ({"success": True}, {})
    assert agent._picture_for_the_set("Launch", [
        {"platform": "linkedin", "copy": "Professional decision and workflow"},
        {"platform": "Instagram", "copy": "Save this visual checklist"},
    ])
    assert briefs[0]["platform"] == "instagram"
    assert briefs[0]["post_copy"] == "Save this visual checklist"


def test_jordan_gets_his_own_card_under_quinn_while_he_designs(monkeypatch):
    """The founder asked where Jordan was: the designer runs inside Quinn's call, and an
    activity line alone gave him no card - cards are built from node events."""
    agent = quinn()
    agent._orch_node_id = "quinn-node"
    events = []
    agent._emit_orch = lambda **e: events.append(e)
    posts = [{"platform": "linkedin", "copy": "Launch today"}]
    agent._posts_this_turn = posts
    agent._preview_this_turn = [dict(posts[0])]
    designer_result(monkeypatch, {"success": True, "asset_id": "bad", "qa_pass": False, "qa_issues": "x"})
    agent._request_image({"headline": "Launch today", "platform": "linkedin"})

    start = next(e for e in events if e.get("event") == "node_start")
    assert start["agent"] == "Jordan" and start["role"] == "creative designer"
    assert start["parent_id"] == "quinn-node" and "Quinn" in start["task"]
    done = next(e for e in events if e.get("event") == "node_done")
    assert done["id"] == start["id"] and done["duration_ms"] >= 0     # closed even when QA fails
