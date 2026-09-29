"""The company's own writing as the article's voice (writer_research._voice_sample).
Offline: page fetches are stubbed."""

from types import SimpleNamespace

from app.agents.marketing.content_writer import ContentWriter

HOME = "https://client.example/"
POST_A = "https://client.example/post/why-drainage-fails"
POST_B = "https://client.example/post/how-septic-depth-is-set"
SAME = "https://client.example/post/what-homeowners-overlook-before-a-tear-down"
MENU = "Services Demolition Driveway Excavation Grading Land Clearing Site Preparation Septic Repair"
BIO = "Client Excavating is a trusted company serving the valley and the towns around it daily."


def para(n: int, topic: str) -> str:
    return " ".join(f"{topic} sentence {i} states one plain fact about the work." for i in range(n))


def writer(client: str = HOME, own: str = "", html: dict | None = None, pages: dict | None = None):
    w = object.__new__(ContentWriter)
    w.company_id, w._task = "c", "x"
    w._job = SimpleNamespace(request="x")
    w._foreign_site_url = lambda: client
    w._company_website = lambda: own
    w._client_pages = lambda topic="": {"home": {"text": "Home page prose " * 20},
                                        "subpages": [("About page", {"text": "About prose " * 20})]}
    html = html or {}
    pages = pages or {}

    import app.services.analytics.site_reader as sr

    def get_public(url, limit, timeout=15):
        body = html.get(url.rstrip("/") + ("/" if url.rstrip("/") + "/" == HOME else ""), "")
        body = html.get(url, body)
        return SimpleNamespace(status_code=200 if body else 404, text=body)

    def read_site(url, max_blocks=30):
        blocks = pages.get(url)
        return {"success": bool(blocks), "text_blocks": blocks or []}

    w._stubs = (sr, get_public, read_site)
    return w


def run(w, monkeypatch, topic="What Homeowners Overlook Before a Tear-Down"):
    sr, get_public, read_site = w._stubs
    monkeypatch.setattr(sr, "get_public", get_public)
    monkeypatch.setattr(sr, "read_site", read_site)
    return w._voice_sample(topic)


def test_two_posts_without_the_one_on_this_topic_and_without_shared_boxes(monkeypatch):
    links = "".join(f'<a href="{u}">x</a>' for u in (SAME, POST_A, POST_B))
    w = writer(html={HOME: links}, pages={
        POST_A: [MENU, para(20, "Drainage"), BIO],
        POST_B: [MENU, para(20, "Septic"), BIO],
        SAME: [para(20, "Teardown")],
    })
    sample = run(w, monkeypatch)
    assert "Drainage sentence" in sample and "Septic sentence" in sample
    assert "Teardown" not in sample                  # never the post on this topic
    assert MENU not in sample and BIO not in sample  # on both posts: menu, author box


def test_posts_found_through_the_blog_index_when_home_links_none(monkeypatch):
    w = writer(html={HOME: '<a href="/blog">Blog</a>',
                     "https://client.example/blog": f'<a href="{POST_A}">a</a>'},
               pages={POST_A: [para(20, "Drainage")]})
    assert "Drainage sentence" in run(w, monkeypatch)


def test_a_client_without_a_blog_gives_its_site_pages(monkeypatch):
    w = writer(html={HOME: "<p>no posts</p>"})
    sample = run(w, monkeypatch)
    assert "Home page prose" in sample and "About prose" in sample


def test_our_own_site_without_a_blog_gives_its_homepage(monkeypatch):
    w = writer(client="", own="https://ours.example",
               html={"https://ours.example/": "<p>none</p>"},
               pages={"https://ours.example/": [para(4, "Ours")]})
    assert "Ours sentence" in run(w, monkeypatch)


def test_no_site_means_no_sample(monkeypatch):
    assert run(writer(client="", own=""), monkeypatch) == ""


def test_the_writer_is_briefed_with_the_register_and_the_sample():
    system = ContentWriter._WRITER_SYSTEM
    assert "REGISTER" in system and "third person" in system
    assert "Speak to the reader as 'you'" not in system
    brief = ContentWriter._voice_brief("Their own words.")
    assert "VOICE SAMPLE" in brief and "Their own words." in brief
    assert "no sentence, fact or claim" in brief
