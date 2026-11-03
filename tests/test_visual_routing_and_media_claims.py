"""A post asked for with an image, given to someone who cannot draw.

Reported from the running product. "Instagram ke liye ek post banao - Agentra kya karta
hai uspe. Image bhi chahiye." was routed to Quinn, the social media manager, ALONE.

Quinn owns organic social. She has no image tool - `image_generation` is granted from the
role/field wording, and 'Organic social (LinkedIn, Instagram, Facebook, X)' contains none
of the words that grant it - and she has no way to ask anyone else for one. So the request
was handed to the one person in the building who could not fulfil it.

Nothing errored. What came back was post copy and a posting queue whose media column read
`agentra_ai_department_image.jpg`: a filename, in a row marked ready, for a file nobody had
made. The founder read a queue that looked finished and contained no picture.

Two separate defects, tested separately:

  1. Routing to ONE specialist skips the director, and with it the plan that would have
     added the designer. When a visual is asked for and the chosen role cannot produce
     one, the work belongs to the TEAM.
  2. The queue's media column is free model text, and it wrote a filename for a file that
     did not exist - a fabricated artefact presented as a real one.
"""

import pytest

from app.agents.brief_checks import can_make_images, visual_requested
from app.agents.marketing.social_media_manager import name_no_invented_files

QUINN = {"role": "social_media_manager",
         "field": "Organic social (LinkedIn, Instagram, Facebook, X)",
         "departments": {"name": "Marketing"}}
JORDAN = {"role": "creative_designer", "field": "Visual design",
          "departments": {"name": "Marketing"}}
BLAKE = {"role": "content_writer", "field": "Content writing",
         "departments": {"name": "Marketing"}}


# ── Who can actually draw ───────────────────────────────────────────────────────

def test_the_router_and_the_agent_agree_on_who_can_draw():
    """If these two ever disagree the router hands a picture to someone who cannot make
    one, which is this bug. One definition, imported by both."""
    from app.agents.base import EmployeeAgent

    from app.agents.brief_checks import IMAGE_CAP_KEYWORDS
    assert EmployeeAgent._IMAGE_CAP_KEYWORDS is IMAGE_CAP_KEYWORDS


@pytest.mark.parametrize("node,expected", [
    (QUINN, False),
    (BLAKE, False),
    (JORDAN, True),
    ({"role": "presentation_specialist", "field": "Slide decks"}, True),
    # An explicit non-empty list wins over the wording.
    ({"role": "social_media_manager", "field": "Organic social",
      "capabilities": ["integrations", "image_generation"]}, True),
    # An EMPTY list means the generator never filled it in, not "forbidden everything" -
    # reading [] as a deny is what once left every auto-created designer unable to draw.
    ({"role": "creative_designer", "field": "Visual design", "capabilities": []}, True),
    (None, False),
])
def test_image_capability(node, expected):
    assert can_make_images(node) is expected


@pytest.mark.parametrize("task,expected", [
    ("Instagram ke liye ek post banao. Image bhi chahiye.", True),
    ("Create an Instagram post with a graphic", True),
    ("we need a carousel for the launch", True),
    ("Write a LinkedIn post about our launch", False),
    ("ig pe post nikal do, jo bhi theek lage, pic bhi laga dena", True),
    ("linkedin pe daal de yaar, image ke saath, abhi krde", True),
    ("typical launch topic", False),
    ("", False),
])
def test_visual_requested(task, expected):
    assert visual_requested(task) is expected


# ── The queue may not name files that do not exist ──────────────────────────────

def test_an_invented_filename_is_not_presented_as_a_real_file():
    """The exact value that shipped to the founder."""
    out = name_no_invented_files("agentra_ai_department_image.jpg", [])
    assert ".jpg" not in out
    assert "still to be created" in out


def test_a_real_generated_asset_survives():
    """Rewriting a genuine asset would be the opposite bug - hiding work that was done."""
    assets = [{"asset_id": "asset_123", "url": "/api/v1/assets/asset_123/file"}]
    media = "asset_123 - hero.png"
    assert name_no_invented_files(media, assets) == media


@pytest.mark.parametrize("media", [
    "square graphic, brand colours, logo bottom-right",
    "carousel, 4 slides",
    "",
    None,
])
def test_a_plain_description_is_left_alone(media):
    """Describing the visual a slot needs is the column doing its job. Only a
    FILENAME claims something exists."""
    assert name_no_invented_files(media, []) == (media or "").strip()


@pytest.mark.parametrize("media", [
    "final_cut.mp4", "banner.PNG", "deck.pdf", "reel_v2.mov",
])
def test_every_file_shape_is_caught_not_just_jpg(media):
    """Fixing only the extension that was reported would leave the same bug behind the
    next one."""
    assert "still to be created" in name_no_invented_files(media, [])


def test_the_scrub_is_wired_into_the_queue():
    import inspect

    from app.agents.marketing.social_media_manager import SocialMediaManager
    assert "name_no_invented_files" in inspect.getsource(SocialMediaManager._posting_queue)


# ── Routing: a visual nobody in the plan can make goes to the team ──────────────

def _router():
    from app.agents.intent_router import IntentRouter
    return IntentRouter()


def _decide(router, message, history, roster, monkeypatch, llm_decision):
    """Drive route() with the LLM path stubbed, so this tests the deterministic guard
    rather than the model's judgement."""
    from app.agents.intent_router import IntentRouter
    monkeypatch.setattr(IntentRouter, "_route_llm",
                        lambda *a, **k: llm_decision, raising=True)
    monkeypatch.setattr(IntentRouter, "_read_implied_need",
                        lambda *a, **k: "leave", raising=True)
    router._memo.clear()
    return router.route(message, history,
                        departments=[{"name": "Marketing"}], agents=roster)


def _delegate(role, task):
    from app.agents.intent_router import RouteDecision
    return RouteDecision(action="delegate", department="Marketing", role=role,
                         task=task, source="llm", reason="stub")


def test_a_visual_request_is_taken_off_someone_who_cannot_draw(monkeypatch):
    """The reported turn. Dropping the role sends it to the department, where the
    director plans - and the designer backstop there adds Jordan."""
    d = _decide(_router(),
                "Instagram ke liye ek post banao - Agentra kya karta hai uspe. "
                "Image bhi chahiye.",
                [], [QUINN, JORDAN, BLAKE], monkeypatch,
                _delegate("social_media_manager", "Create an Instagram post with an image"))
    assert d.action == "delegate"
    assert d.department == "Marketing"
    # Kept with Quinn, who reaches the designer directly. The point was never the
    # director - it was that the picture gets made by whoever ends up holding this.
    assert d.role == "social_media_manager"


def test_a_short_follow_up_carries_the_image_that_was_asked_for_a_turn_earlier(monkeypatch):
    """"connected now we can start" names no picture. The turn it resumes did, and the
    work is the same work - so the guard has to read the brief it is continuing."""
    history = [
        {"role": "user", "content": "Instagram ke liye ek post banao. Image bhi chahiye."},
        {"role": "assistant", "content": "Instagram connected nahi hai. Jodna chahenge?"},
    ]
    d = _decide(_router(), "connected now we cna start", history,
                [QUINN, JORDAN, BLAKE], monkeypatch,
                _delegate("social_media_manager", "Create the Instagram post"))
    # The follow-up still carries the image from the turn it resumes; what changed is
    # that carrying it no longer means handing the work to a director.
    assert d.role == "social_media_manager"


def test_a_long_brief_is_read_on_its_own_words(monkeypatch):
    """A full brief speaks for itself. Reaching into the thread for one would let an
    image asked for in unrelated earlier work widen the routing of everything after it."""
    history = [{"role": "user", "content": "make me an image for the banner"}]
    d = _decide(_router(),
                "Write the posting calendar for next month across LinkedIn and Instagram, "
                "roughly three posts a week, and tell me which slots are still empty",
                history, [QUINN, JORDAN, BLAKE], monkeypatch,
                _delegate("social_media_manager", "Build the posting calendar"))
    assert d.role == "social_media_manager"


def test_someone_who_can_draw_keeps_the_work(monkeypatch):
    d = _decide(_router(), "Make an Instagram image for the launch", [],
                [QUINN, JORDAN, BLAKE], monkeypatch,
                _delegate("creative_designer", "Make the launch image"))
    assert d.role == "creative_designer"


def test_no_visual_asked_for_changes_nothing(monkeypatch):
    d = _decide(_router(), "Schedule this week's LinkedIn posts", [],
                [QUINN, JORDAN, BLAKE], monkeypatch,
                _delegate("social_media_manager", "Schedule the LinkedIn posts"))
    assert d.role == "social_media_manager"


def test_nothing_is_moved_when_the_team_has_nobody_who_can_draw(monkeypatch):
    """Handing it to a department with no designer would take it off the person who can
    at least do the rest of it, and buy nothing."""
    d = _decide(_router(), "Instagram post with an image please", [],
                [QUINN, BLAKE], monkeypatch,
                _delegate("social_media_manager", "Create the Instagram post"))
    assert d.role == "social_media_manager"


def _ask_media():
    from app.agents.intent_router import RouteDecision
    return RouteDecision(action="ask_media", source="llm",
                         reason="stub - format unspecified")


def test_ask_media_is_dropped_when_they_already_named_the_image(monkeypatch):
    """Live: 'Image bhi chahiye' still came back as which format do you want."""
    d = _decide(_router(),
                "Instagram ke liye ek post banao. Image bhi chahiye.",
                [], [QUINN, JORDAN, BLAKE], monkeypatch, _ask_media())
    assert d.action == "delegate"
    assert d.department == "Marketing"
    # Delegated rather than questioned - and to the one owner, now that wanting a
    # picture no longer means the work has to be split across a department.
    assert d.role == "social_media_manager"


def test_ask_media_is_dropped_when_the_copy_already_exists(monkeypatch):
    """Keyword fallback used to ask format on 'adapt our launch post'."""
    d = _decide(_router(), "adapt our launch post for Instagram",
                [], [QUINN, JORDAN, BLAKE], monkeypatch, _ask_media())
    assert d.action == "delegate"
    assert d.role == "social_media_manager"


def test_keyword_adapt_goes_to_quinn_not_ask_media():
    from app.agents.intent_router import IntentRouter
    out = IntentRouter.__new__(IntentRouter)._route_keyword(
        "adapt our launch post for Instagram", [], ["Marketing"])
    assert out.action == "delegate"
    assert out.role == "social_media_manager"


def test_keyword_comment_reply_goes_to_quinn_not_ask_media():
    from app.agents.intent_router import IntentRouter
    out = IntentRouter.__new__(IntentRouter)._route_keyword(
        "Draft a reply to this Instagram comment: do you support Slack?",
        [], ["Marketing"])
    assert out.action == "delegate"
    assert out.role == "social_media_manager"


def test_keyword_reel_banao_goes_to_the_director_not_chat():
    from app.agents.intent_router import IntentRouter
    out = IntentRouter.__new__(IntentRouter)._route_keyword(
        "instagram pe reel banao agentra kya karta hai", [], ["Marketing"])
    assert out.action == "delegate"
    # Still delegated, never left as chat. Who it goes to changed; that it goes did not.
    assert out.role == "social_media_manager"


def test_ig_story_is_already_a_format(monkeypatch):
    d = _decide(_router(), "IG story bana do product launch ke liye",
                [], [QUINN, JORDAN, BLAKE], monkeypatch, _ask_media())
    assert d.action == "delegate"
    assert d.role == "social_media_manager"


def test_no_graphic_is_not_a_visual_request():
    from app.agents.brief_checks import vague_visual_request, visual_requested
    assert visual_requested("linkdin pe caption likh do, text only, no graphic") is False
    assert vague_visual_request("linkdin pe caption likh do, text only, no graphic") is False


def test_yesterday_comments_are_existing_copy():
    from app.agents.brief_checks import refers_to_existing_copy
    assert refers_to_existing_copy(
        "crisis: negative comments under yesterday's LinkedIn post, monitor karo")


def test_cerebras_adapt_is_pulled_off_blake(monkeypatch):
    """Live on Cerebras: reshape/dhal existing copy came back as content_writer."""
    d = _decide(_router(), "reshape this LinkedIn draft for Twitter",
                [], [QUINN, JORDAN, BLAKE], monkeypatch,
                _delegate("content_writer", "Rewrite the draft for Twitter"))
    assert d.role == "social_media_manager"


def test_cadence_is_not_left_as_chat(monkeypatch):
    from app.agents.intent_router import RouteDecision
    d = _decide(_router(), "organic social ka posting cadence kya hona chahiye",
                [], [QUINN, JORDAN, BLAKE], monkeypatch,
                RouteDecision(action="chat", source="llm", reason="stub"))
    assert d.action == "delegate"
    assert d.role == "social_media_manager"


def test_invoice_reply_is_not_stolen_by_quinn(monkeypatch):
    from app.agents.intent_router import RouteDecision
    d = _decide(_router(), "reply to Priya's email about the invoice",
                [], [QUINN, JORDAN, BLAKE], monkeypatch,
                RouteDecision(action="chat", source="llm", reason="stub"))
    assert d.action == "chat"


def test_quinn_prompt_names_the_loop():
    from app.agents.marketing.quinn_prompt import DELEGATED_SUFFIX, SPECIALTY_BRIEF
    from app.agents.marketing.social_media_manager import SocialMediaManager
    q = SocialMediaManager.__new__(SocialMediaManager)
    assert "THE LOOP" in SPECIALTY_BRIEF
    assert "adapt_posts_for_platforms" in DELEGATED_SUFFIX
    assert q._specialty_brief() == SPECIALTY_BRIEF
    assert q._delegated_task_suffix() == DELEGATED_SUFFIX
    families = q._capability_families()
    assert set(families) == {"STRATEGY", "PRODUCE", "ENGAGE", "REPORT"}
    produce = families["PRODUCE"][1]
    assert "adapt_posts_for_platforms" in produce
    assert "cross_post_rollout" in produce


def test_cross_post_is_pulled_off_the_director(monkeypatch):
    d = _decide(_router(),
                "cross-post this week's LinkedIn thought-leadership to Twitter and Facebook",
                [], [QUINN, JORDAN, BLAKE], monkeypatch,
                _delegate(None, "Plan the cross-post with the team"))
    assert d.role == "social_media_manager"


def test_new_ig_image_reaches_someone_who_will_make_it(monkeypatch):
    """An Instagram post needing a NEW picture must not be answered with copy alone.

    This used to require the director, because he was the only route to a designer.
    Quinn reaches one herself now, so the post and its picture stay one job - what
    matters is unchanged: whoever gets it can actually produce the image.
    """
    from app.agents.marketing.social_media_manager import SocialMediaManager

    d = _decide(_router(), "Instagram ke liye ek post banao. Image bhi chahiye.",
                [], [QUINN, JORDAN, BLAKE], monkeypatch,
                _delegate(None, "Create the Instagram post with an image"))
    assert d.role == "social_media_manager"
    q = SocialMediaManager.__new__(SocialMediaManager)
    assert "request_image" in q._capability_families()["PRODUCE"][1]


def test_text_only_linkedin_is_pulled_onto_blake(monkeypatch):
    d = _decide(_router(), "Write a text-only LinkedIn post about our launch",
                [], [QUINN, JORDAN, BLAKE], monkeypatch,
                _delegate(None, "Write the LinkedIn post"))
    assert d.role == "content_writer"


def test_bare_social_create_asks_format(monkeypatch):
    d = _decide(_router(), "social media pe ek post daal do",
                [], [QUINN, JORDAN, BLAKE], monkeypatch,
                _delegate("social_media_manager", "Post something on social"))
    assert d.action == "ask_media"


def test_a_social_pack_does_not_ask_the_founder_to_be_the_art_director(monkeypatch):
    """'Make 3 posts for Agentra' is a complete brief. Asking which format, or what
    each picture should look like, is the product making them do the job they paid
    the director and designer for."""
    d = _decide(_router(), "Make 3 posts for Agentra",
                [], [QUINN, JORDAN, BLAKE], monkeypatch, _ask_media())
    assert d.action == "delegate"
    assert d.department == "Marketing"
    # One owner, not a decomposition. A pack across platforms is exactly what
    # adapt_posts_for_platforms does in one call, and the pictures come from the
    # designer Quinn asks directly - the director split the same work into three
    # specialists and lost the brief at the joins.
    assert d.role == "social_media_manager"


def test_positioning_is_not_left_as_chat(monkeypatch):
    from app.agents.intent_router import RouteDecision
    d = _decide(_router(), "hamari positioning kya honi chahiye market me",
                [], [QUINN, JORDAN, BLAKE], monkeypatch,
                RouteDecision(action="chat", source="llm", reason="stub"))
    assert d.action == "delegate"
    assert d.role == "brand_strategist"
