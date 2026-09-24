"""Quinn must only attach Jordan's approved image to its matching post."""

from types import SimpleNamespace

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
