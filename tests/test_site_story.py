"""The site's own words reach the people who write, in the site's own words.

The knowledge sheet is a support sheet: 1,804 characters for a site whose home page held
12,700, and none of its lines, team or offer. An introduction written from it opened on a
category label. These pin the story: read from the home page and its own navigation, quoted,
illustrations left out, saved for a week, and never fetched by a check that runs per post.
"""
import json
from types import SimpleNamespace

import app.services.content.site_story as ss

_HOME = """<html><body><header><nav>
<a href="/">Home</a><a href="/product">Product</a><a href="/ai-team">Our team</a>
<a href="/login">Log in</a><a href="/privacy">Privacy</a><a href="https://elsewhere.example/x">X</a>
<a href="/_next/static/a.css">css</a><a href="/blog/post-1">post</a></nav></header>
<main><h1>Building is easy now.</h1><p>Getting customers is the hard part.</p>
<script>var x = "not text"</script><p>Getting customers is the hard part.</p></main></body></html>"""


def test_the_sites_own_navigation_is_followed_not_its_legal_pages():
    pages = ss._nav_pages("https://ourco.example", _HOME)
    assert pages == ["https://ourco.example/product", "https://ourco.example/ai-team"]


def test_page_text_keeps_the_words_and_drops_scripts_and_repeats():
    text = ss._text_of(_HOME)
    assert "Building is easy now." in text and "not text" not in text
    assert text.count("Getting customers is the hard part.") == 1


def test_the_story_reads_as_one_quoted_block():
    block = ss.render({"lines": ["Building is easy now."],
                       "team": [{"name": "Quinn", "role": "Social Media Manager", "does": "posts"}],
                       "offer": ["Free during early access"]}, "https://ourco.example")
    assert block.startswith("THE SITE'S OWN WORDS")
    assert "- Quinn - Social Media Manager: posts" in block and "Free during early access" in block


def test_nothing_to_say_is_an_empty_block():
    assert ss.render({}, "x") == "" and ss.render({"site": "x"}, "x") == ""


def _agent(tmp_path, monkeypatch, website="https://ourco.example"):
    monkeypatch.setattr("app.services.content.asset_generation_service._STORAGE_ROOT", tmp_path)
    return SimpleNamespace(company_id="co-1", _company_website=lambda: website,
                           _company_name=lambda: "Our Co")


def test_a_per_post_check_never_opens_the_site(tmp_path, monkeypatch):
    agent = _agent(tmp_path, monkeypatch)
    monkeypatch.setattr(ss, "_read", lambda url: (_ for _ in ()).throw(AssertionError("read")))
    assert ss.story_block(agent, fetch=False) == ""


def test_a_saved_story_is_used_without_reading_again(tmp_path, monkeypatch):
    agent = _agent(tmp_path, monkeypatch)
    cache = tmp_path / "co-1" / "brand" / "site_story.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps({"lines": ["Our own line."], "site": "https://ourco.example"}))
    monkeypatch.setattr(ss, "_read", lambda url: (_ for _ in ()).throw(AssertionError("read")))
    assert "Our own line." in ss.story_block(agent, fetch=False)
    assert "Our own line." in ss.story_block(agent)


def test_a_fresh_read_keeps_only_the_story_and_saves_it(tmp_path, monkeypatch):
    agent = _agent(tmp_path, monkeypatch)
    monkeypatch.setenv("SITE_STORY_FETCH", "1")
    monkeypatch.setattr(ss, "_read", lambda url: _HOME)
    seen = {}

    def ask(prompt):
        seen["prompt"] = prompt
        return {"lines": ["Building is easy now."], "examples": ["48 leads enriched"],
                "team": [{"name": "Quinn", "role": "Social Media Manager"}]}
    monkeypatch.setattr(ss, "_ask", ask)
    story = ss.site_story(agent)
    assert story["lines"] == ["Building is easy now."] and "examples" not in story
    assert "Leave out every illustration" in seen["prompt"]
    assert (tmp_path / "co-1" / "brand" / "site_story.json").exists()


def test_tests_and_switched_off_runs_never_read_the_site(tmp_path, monkeypatch):
    agent = _agent(tmp_path, monkeypatch)
    monkeypatch.setenv("SITE_STORY_FETCH", "0")
    monkeypatch.setattr(ss, "_read", lambda url: (_ for _ in ()).throw(AssertionError("read")))
    assert ss.site_story(agent) == {}


def test_the_judge_holds_the_sites_words_after_the_founders(tmp_path, monkeypatch):
    from app.agents.marketing.social_copy import SocialCopyMixin
    monkeypatch.setattr(ss, "story_block", lambda agent, fetch=True: (
        "THE SITE'S OWN WORDS (x, quoted):\n- Quinn - Social Media Manager"))
    m = SocialCopyMixin.__new__(SocialCopyMixin)
    m._job = SimpleNamespace(request="introduce us")
    m.company_id = "co-1"
    m._brand_profile_block = lambda: ""
    src = m.claim_sources()
    assert src.index("WHAT THE FOUNDER SAID") < src.index("THE SITE'S OWN WORDS")


def test_what_it_sells_and_its_shape_lead_the_story():
    block = ss.render({"idea": ["Don't build agents. Build organizations."],
                       "structure": [{"name": "Marketing", "status": "Live", "lead": "Taylor",
                                      "people": ["Quinn", "Blake"]},
                                     {"name": "HR & People", "status": "Coming soon"}],
                       "what_you_get": ["SEO fixes"]}, "https://ourco.example")
    assert block.index("What it sells, at heart") < block.index("How it is organised") \
        < block.index("What comes back")
    assert "- Marketing (Live) - led by Taylor - Quinn, Blake" in block
    assert "- HR & People (Coming soon)" in block


# ── A site that turns away a plain request is read the way a browser reads it ────────────

def test_a_refused_site_is_read_through_the_browser(monkeypatch):
    import httpx
    import app.services.analytics.site_reader as sr
    monkeypatch.setattr(sr, "_public_http", lambda u: True)
    monkeypatch.setattr(sr, "_get_public", lambda *a, **k: httpx.Response(
        403, content=b"denied", request=httpx.Request("GET", "https://shop.example")))
    monkeypatch.setattr(sr, "_browser_html", lambda u: (
        '<html><head><title>Shop</title><link rel="icon" href="/mark.png" sizes="512x512">'
        '</head><body><h1>Run further</h1><img src="/shoe.jpg" alt="trail shoe"></body></html>'))
    got = sr.read_site("https://shop.example")
    assert got["success"] and got["title"] == "Shop"
    assert any("shoe.jpg" in c["url"] for c in got["image_candidates"])


def test_a_page_that_is_not_there_is_not_retried_in_a_browser(monkeypatch):
    import httpx
    import app.services.analytics.site_reader as sr
    monkeypatch.setattr(sr, "_public_http", lambda u: True)
    monkeypatch.setattr(sr, "_get_public", lambda *a, **k: httpx.Response(
        404, content=b"", request=httpx.Request("GET", "https://shop.example")))
    monkeypatch.setattr(sr, "_browser_html", lambda u: (_ for _ in ()).throw(AssertionError("browser")))
    assert sr.read_site("https://shop.example")["success"] is False


def test_a_picture_the_site_labels_is_the_sites_own_name():
    import app.services.content.designed_page as dp
    labels = ["Nike Pegasus 42 GORE-TEX", "MOON SHOE"]
    assert dp._labelled('"Nike Pegasus GORE-TEX" - No source lists it', labels)
    assert not dp._labelled('"Pegasus Ultra 9" - invented', labels)
