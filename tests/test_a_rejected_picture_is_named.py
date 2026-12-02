"""A transition post lost its picture and half a sentence: the founder's own link was cut
because it was written with https:// and the post wrote it bare, the picture was rejected over
an address bar the designer drew, and the reply then called the picture optional.
Mocked: no model, no network."""

from pathlib import Path
from types import SimpleNamespace

from app.agents.marketing.social_media_manager import SocialMediaManager

ROOT = Path(__file__).resolve().parents[1]


def _quinn(task=""):
    q = SocialMediaManager.__new__(SocialMediaManager)
    q.company_id, q.node, q._task = "co", {"name": "Quinn", "role": "social_media_manager"}, task
    q._company_website = lambda: "https://ourco.live"
    q._generated_assets = []
    q.account_post_limits = lambda: {"twitter": 280, "linkedin": 3000}
    return q


def test_the_founder_s_link_stays_when_the_post_writes_it_without_https():
    posts = [{"copy": "The old project now lives at oldproject.com. Visit ourco.live to see more."}]
    out = _quinn().ground_social_urls(posts, "the old project is now https://oldproject.com but")
    assert out[0]["copy"] == posts[0]["copy"]


def test_a_link_nobody_gave_is_still_taken_out():
    posts = [{"copy": "Read more at madeup.com today."}]
    out = _quinn().ground_social_urls(posts, "the old project is now https://oldproject.com")
    assert "madeup.com" not in out[0]["copy"]


def test_the_designer_is_told_to_draw_no_address_bar():
    import app.services.content.canvas_designer as cd
    assert "with no browser address bar" in cd._BRIEF
    src = (ROOT / "app/services/content/canvas_designer.py").read_text(encoding="utf-8")
    assert "Draw no browser address bar" in src


def test_the_set_s_picture_keeps_the_reason_it_was_rejected(monkeypatch):
    from app.repositories.agent_repository import AgentRepository
    designer = SimpleNamespace(_design_creative=lambda brief: (
        {"success": True, "qa_pass": False, "asset_id": "a1",
         "qa_issues": "an address that is not the company's own"}, {}))
    monkeypatch.setattr(AgentRepository, "get_all_by_company", lambda *_: [
        {"id": "j", "name": "Jordan", "role": "creative_designer"}])
    monkeypatch.setattr("app.agents.registry.agent_for", lambda *_: designer)
    q = _quinn("Write one X post about the move")
    q._llm_json_ctx = lambda *a, **k: {"line1": "From the old project", "line2": "", "subline": ""}
    assert q._picture_for_the_set("move", [{"platform": "twitter", "copy": "We moved."}]) is False
    assert "address that is not the company's own" in q._set_picture_refused


def _adapted(monkeypatch, refused):
    q = _quinn("Write one X post about the move.")
    q._llm_json_ctx = lambda *a, **k: {"posts": [{"platform": "twitter", "copy": "We moved."}]}
    same = lambda posts, *a, **k: posts
    for name in ("ensure_social_platforms", "differentiate_social_posts", "ground_social_urls",
                 "grow_thin", "humanize_social", "dedupe_within_platform", "_improve_copy_fields",
                 "edit_social_set", "strip_social_dashes", "ensure_publish_language"):
        setattr(q, name, same)
    q.social_shape_brief = lambda **k: ""
    q._recent_openings = lambda: []
    q.post_targets = lambda n=None: {}
    q._task_targets_foreign_site = lambda: False
    q.brief_rules_out_announcement = lambda t: False
    q.drop_invented_specifics = lambda posts: []
    q.ensure_sourced = lambda posts, t: []
    q._store_drafts = lambda t, posts: None
    q._publish_table = q._auto_save = lambda *a, **k: None
    q.provider_connected = lambda p: True
    q._remaining_image_count = lambda: 1

    def picture(topic, posts):
        q._set_picture_refused = refused
        return False
    q._picture_for_the_set = picture
    monkeypatch.setattr("app.agents.language_pref.publish_language_instruction", lambda *a: "")
    result, _ = q._adapt_posts_for_platforms({"source_topic": "move", "platforms": ["twitter"]})
    return result


def test_a_rejected_picture_is_said_and_not_asked_for_again(monkeypatch):
    result = _adapted(monkeypatch, "an address that is not the company's own.")
    assert result["picture_not_passed"].startswith("an address")
    assert "Never call the picture optional" in result["instruction"]
    assert "Call `request_image`" not in result["instruction"]


def test_a_picture_never_attempted_is_still_asked_for(monkeypatch):
    result = _adapted(monkeypatch, "")
    assert "picture_not_passed" not in result
    assert "Call `request_image`" in result["instruction"]


# ── News is written from the founder's facts, once, and left alone ─────────────────────────

def test_the_founder_s_own_request_is_a_source(monkeypatch):
    from app.repositories.agent_repository import AgentRepository
    monkeypatch.setattr(AgentRepository, "get_company", lambda self, cid: {})
    monkeypatch.setattr("app.services.content.founder_voice.as_source", lambda cid: "")
    q = _quinn()
    q._brand_profile_block = lambda: ""
    q._job = SimpleNamespace(request="the old project now lives at oldproject.com")
    monkeypatch.setattr(AgentRepository, "get_company",
                        lambda self, cid: {"knowledge": "site text " * 2000})
    src = q.claim_sources()
    # First: the judges read the first 9,000 characters, and the site's text fills them.
    assert src.startswith("WHAT THE FOUNDER SAID IN THIS REQUEST:\n"
                          "the old project now lives at oldproject.com")


def _news_run(monkeypatch, intent, earlier=None, platforms=("twitter",)):
    q = _quinn("Write one X post about the move.")
    q._job = SimpleNamespace(request="our old project moved, write a post about it")
    q._intent = intent
    prompts, ran = [], []
    q._llm_json_ctx = lambda prompt, *a, **k: prompts.append(prompt) or {
        "posts": [{"platform": "twitter", "copy": "We moved."}]}
    same = lambda posts, *a, **k: posts
    for name in ("ensure_social_platforms", "ground_social_urls", "dedupe_within_platform",
                 "strip_social_dashes", "ensure_publish_language"):
        setattr(q, name, same)
    for name in ("differentiate_social_posts", "grow_thin", "humanize_social",
                 "_improve_copy_fields", "edit_social_set"):
        setattr(q, name, lambda posts, *a, _n=name, **k: ran.append(_n) or posts)
    q.social_shape_brief = lambda **k: ""
    q._recent_openings = lambda: []
    q.post_targets = lambda n=None: {}
    q._task_targets_foreign_site = lambda: False
    q.drop_invented_specifics = lambda posts: []
    q.ensure_sourced = lambda posts, t: []
    q._store_drafts = lambda t, posts: None
    q._publish_table = q._auto_save = lambda *a, **k: None
    q.provider_connected = lambda p: True
    q._remaining_image_count = lambda: 0
    q._picture_for_the_set = lambda t, posts: False
    if earlier is not None:
        q._posts_this_turn = earlier
    monkeypatch.setattr("app.agents.language_pref.publish_language_instruction", lambda *a: "")
    result, _ = q._adapt_posts_for_platforms({"source_topic": "move", "platforms": list(platforms)})
    return result, prompts, ran, q


def test_news_gets_the_news_brief_and_none_of_the_rewrites(monkeypatch):
    result, prompts, ran, q = _news_run(monkeypatch, {"news": True})
    assert result["success"] and q._announcing is True
    assert "THIS POST IS THE FOUNDER'S NEWS" in prompts[0]
    assert ran == []


def test_a_post_that_is_not_news_still_gets_the_rewrites(monkeypatch):
    result, prompts, ran, q = _news_run(monkeypatch, {"news": False})
    assert "THIS POST IS THE FOUNDER'S NEWS" not in prompts[0]
    assert "differentiate_social_posts" in ran and "edit_social_set" in ran


def test_a_second_set_for_the_same_feed_is_not_written(monkeypatch):
    done = [{"platform": "twitter", "copy": "Already written."}]
    result, prompts, ran, q = _news_run(monkeypatch, {"news": True}, earlier=done)
    assert result["already_written"] is True and prompts == []


def test_a_schedule_nobody_asked_for_is_held():
    q = _quinn()
    q._intent = {"schedule": False}
    result, action = q._posting_queue({"campaign": "Move"})
    assert action["type"] == "error" and "not for it to be scheduled" in result["error"]


def test_a_run_with_no_founder_request_keeps_its_schedule_tools():
    q = _quinn()
    assert q._founder_intent() == {} and q._schedule_not_asked("posting_queue") is None


def test_the_summary_does_not_write_off_a_rejected_picture():
    q = _quinn()
    q._picture_rejections = ["garbled text: Paywont. The post this image was for is still owed"]
    q._posts_this_turn = [{"platform": "twitter", "copy": "We moved."}]
    out = q._say_what_became_of_the_picture(
        "Both posts are ready.\n- No image is needed for the X post.\n"
        "| X | We moved. | - (no image required) | Ready |")
    assert "No image is needed" not in out and "no image required" not in out
    assert "| X | We moved. | picture did not pass review | Ready |" in out
    assert "did not pass review (garbled text: Paywont)" in out


def test_a_picture_nobody_drew_leaves_the_summary_alone():
    q = _quinn()
    q._posts_this_turn = [{"platform": "twitter", "copy": "We moved."}]
    text = "Text-only, as asked: no image is needed for the X post."
    assert q._say_what_became_of_the_picture(text) == text


def test_news_reaches_the_designer_as_a_card(monkeypatch):
    from app.repositories.agent_repository import AgentRepository
    briefs = []
    designer = SimpleNamespace(_design_creative=lambda brief: briefs.append(brief) or (
        {"success": True, "qa_pass": True, "asset_id": "a1"}, {}))
    monkeypatch.setattr(AgentRepository, "get_all_by_company", lambda *_: [
        {"id": "j", "name": "Jordan", "role": "creative_designer"}])
    monkeypatch.setattr("app.agents.registry.agent_for", lambda *_: designer)
    q = _quinn("Write one X post about the move")
    q._announcing = True
    q._request_image({"headline": "We moved", "platform": "twitter"})
    assert briefs[0]["news"] is True
    import app.services.content.canvas_designer as cd
    assert "no product screen, app window" in cd._NEWS_CARD


def test_copy_goes_to_hydrogen_wherever_a_gemini_key_is_set(monkeypatch):
    import importlib
    import app.core.config as config
    import app.services.content.prose_model as prose_model
    monkeypatch.delenv("COPY_LLM_PROVIDERS", raising=False)
    monkeypatch.setattr(config, "GEMINI_API_KEY", "key")
    try:
        assert importlib.reload(prose_model).COPY_PROVIDERS == ["gemini:gemini-4-hydrogen"]
        monkeypatch.setattr(config, "GEMINI_API_KEY", "")
        assert importlib.reload(prose_model).COPY_PROVIDERS == []
    finally:
        monkeypatch.setenv("COPY_LLM_PROVIDERS", "")
        importlib.reload(prose_model)


def test_a_turn_that_only_wrote_posts_answers_with_them():
    q = _quinn()
    q._preview_this_turn = [{"platform": "twitter", "copy": "Our old project now lives at oldproject.com."}]
    q._adapt_notes = ["Cut to fit twitter: 300 -> 270 characters of 280."]
    summary = "**LinkedIn post**\nWe are moving back to the core platform. Use the form in our bio."
    out = q._posts_as_written(summary, [{"type": "adapt_posts_for_platforms"}], [])
    assert out == ("**X post**\nOur old project now lives at oldproject.com.\n\n"
                   "Cut to fit twitter: 300 -> 270 characters of 280.")


def test_a_turn_that_also_planned_keeps_its_summary():
    q = _quinn()
    q._preview_this_turn = [{"platform": "twitter", "copy": "We moved."}]
    summary = "Here is the week's queue and the post."
    out = q._posts_as_written(summary, [{"type": "adapt_posts_for_platforms"},
                                        {"type": "posting_queue"}], [])
    assert out == summary


def test_the_news_card_carries_no_web_address():
    import app.services.content.canvas_designer as cd
    assert "no web address" in cd._NEWS_CARD


def test_a_place_that_is_not_a_feed_does_not_cancel_the_feed_beside_it(monkeypatch):
    result, prompts, ran, q = _news_run(monkeypatch, {"news": True}, platforms=("twitter", "website"))
    assert result["success"] and [p["platform"] for p in q._posts_this_turn] == ["twitter"]


def test_a_post_asked_for_and_never_written_by_a_tool_is_written_at_the_end():
    q = _quinn("Create a transition post")
    q._intent = {"post": True}
    wrote = []
    q._adapt_posts_for_platforms = lambda args: wrote.append(args) or (
        {"success": True}, {"type": "adapt_posts_for_platforms",
                            "social_posts": [{"platform": "twitter", "copy": "We moved."}]})
    actions = [{"type": "error", "tool": "adapt_posts_for_platforms"}]
    q._ensure_a_post_exists(actions)
    assert wrote and actions[-1]["social_posts"][0]["copy"] == "We moved."


def test_no_post_is_written_when_none_was_asked_for():
    q = _quinn("What should our X strategy be?")
    q._intent = {"post": False}
    q._adapt_posts_for_platforms = lambda args: (_ for _ in ()).throw(AssertionError("wrote a post"))
    q._ensure_a_post_exists([])


def test_the_card_line_carries_no_address(monkeypatch):
    q = _quinn("Write one X post about the move")
    q._llm_json_ctx = lambda *a, **k: {"line1": "Our old project moved to oldproject.com",
                                       "line2": "", "subline": ""}
    asked = []
    q._request_image = lambda brief: asked.append(brief) or ({"success": True}, {})
    q._picture_for_the_set("move", [{"platform": "twitter", "copy": "We moved."}])
    assert asked[0]["headline"] == "Our old project moved"


def test_no_picture_is_drawn_for_a_post_that_was_never_written(monkeypatch):
    from app.repositories.agent_repository import AgentRepository
    monkeypatch.setattr(AgentRepository, "get_all_by_company",
                        lambda *_: (_ for _ in ()).throw(AssertionError("asked the designer")))
    q = _quinn("Write one X post about the move")
    q._posts_this_turn = [{"platform": "twitter", "copy": "We moved."}]
    result, action = q._request_image({"headline": "We moved", "platform": "linkedin"})
    assert action["type"] == "error" and "No linkedin post was written" in result["error"]


def test_a_memory_read_does_not_bring_the_summary_back():
    q = _quinn()
    q._preview_this_turn = [{"platform": "twitter", "copy": "We moved."}]
    out = q._posts_as_written("No image required for X.", [
        {"type": "adapt_posts_for_platforms"}, {"type": "memory_recalled"}, {"type": "error"}], [])
    assert out == "**X post**\nWe moved."


# ── The founder's own words are not an unsourced claim, however they were typed ──────────

def _said(text):
    from types import SimpleNamespace
    from app.agents.marketing.social_copy import SocialCopyMixin
    m = SocialCopyMixin.__new__(SocialCopyMixin)
    m._job = SimpleNamespace(request=text)
    return m


_TYPED = ("frist our co was an old blokchain projct which is now https://oldproject.com but "
          "the page is same, it was ourco.example at that time, now i wnat a post for what we build")


def test_the_founders_typo_ridden_facts_are_theirs():
    m = _said(_TYPED)
    assert m._founder_said("our blockchain project formerly at ourco.example")
    assert m._founder_said("has moved to https://oldproject.com")


def test_an_address_they_never_typed_is_still_a_claim():
    assert not _said(_TYPED)._founder_said("our blockchain project now at app.ourco.example")


def test_a_figure_is_never_theirs_by_resemblance():
    assert not _said(_TYPED)._founder_said("our blockchain project returns 40% a year")


def test_a_promise_they_never_made_is_still_a_claim():
    assert not _said(_TYPED)._founder_said("guaranteed uptime for every team")


def test_without_the_founders_request_nothing_is_cleared():
    assert not _said("")._founder_said("has moved to https://oldproject.com")


def test_the_judges_finding_on_the_founders_words_is_dropped(monkeypatch):
    m = _said(_TYPED)
    m.claim_sources = lambda: "WHAT THE FOUNDER SAID IN THIS REQUEST:\n" + _TYPED
    m.llm_json = lambda *a, **k: {"claims": [
        {"quote": "has moved to https://oldproject.com", "about": "us", "kind": "named",
         "why": "No source confirms the move"},
        {"quote": "trusted by 500 teams", "about": "us", "kind": "number", "why": "no source"}]}
    body = "Our old project has moved to https://oldproject.com and is trusted by 500 teams today."
    found = m.unsourced_claims(body)
    assert len(found) == 1 and "500" in found[0]


def test_an_introduction_is_told_from_the_sites_words_not_a_category():
    from app.agents.marketing.social_media_manager import _INTRO_BRIEF
    assert "THE SITE'S OWN WORDS" in _INTRO_BRIEF and "never with a category label" in _INTRO_BRIEF


def _intro_quinn(intent, said="introduce our company on X"):
    from types import SimpleNamespace
    from app.agents.marketing.social_media_manager import SocialMediaManager
    q = SocialMediaManager.__new__(SocialMediaManager)
    q._intent = intent
    q._job = SimpleNamespace(request=said)
    return q


def test_the_loops_own_draft_is_not_the_founders_copy():
    q = _intro_quinn({"introduce": True}, said="introduce us. post this: We are Our Co, live today")
    assert q._founder_gave("We are Our Co, live today")
    assert not q._founder_gave("Introducing Our Co - your AI-powered growth team")
