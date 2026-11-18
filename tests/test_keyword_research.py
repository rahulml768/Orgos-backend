"""A brief with no keywords is researched like a person would: the client's site read
properly, real searches and what ranks studied, and only keywords actually seen kept.
Offline: the site, autocomplete and every model call are stubbed."""

from types import SimpleNamespace

import app.services.analytics.site_reader as site_reader
from app.agents.marketing.content_writer import ContentWriter
from app.services.content import keyword_research as kr

POSTS = ("https://smile.com/blog/how-to-choose-the-right-family-dentist-in-simi-valley/\n"
         "https://smile.com/blog/what-services-should-you-expect-from-a-family-dentist/in3 "
         "ke bna, is baar keywords khud nhi bheje")
NCA = ("4. Keywords For Blog - demolition and excavation services\n"
       "5. Second Keyword For Blog - demolition site cleanup, lot preparation services\n"
       "6. Topic - What Do Homeowners Overlook Before a Tear-Down?")


def writer(task: str) -> ContentWriter:
    w = object.__new__(ContentWriter)
    w.company_id, w.node = "co", {"name": "Blake", "role": "content_writer"}
    w._task, w._job = task, None
    w._company_website = lambda: ""
    return w


# Whose keywords these are.

def test_founder_keywords_are_theirs_and_a_guess_from_a_topic_is_not():
    assert writer(NCA)._founder_named(["demolition and excavation services",
                                       "lot preparation services"]) == [
        "demolition and excavation services", "lot preparation services"]
    series = writer(f"{POSTS}\n\nTHIS ARTICLE (1 of 2): How to Choose a Family Dentist "
                    "in Simi Valley")
    assert series._founder_named(["family dentist in Simi Valley"]) == []


# Only what was seen survives.

SIGNALS = {
    "google searches": ["family dentist simi valley", "family dental care simi valley",
                        "aura family dentistry simi valley", "family dentist simi valley reviews"],
    "client site": ["Best Family Dentist in Simi Valley, CA", "Emergency Dentist",
                    "Kid Friendly Dentist"],
}
ANCHOR = ("Best Family Dentist in Simi Valley, CA. Family dental care for all ages. "
          "Emergency Dentist. Kid Friendly Dentist.")
IDENTITY = "Best Family Dentist in Simi Valley, CA"


def test_a_keyword_is_kept_only_where_it_was_seen():
    assert kr.grounded("family dental care in Simi Valley", SIGNALS, ANCHOR) == "google searches"
    assert kr.grounded("emergency dentist in Simi Valley", SIGNALS, ANCHOR, IDENTITY) == \
        "client site"                                   # the menu label plus its own place
    assert kr.grounded("affordable braces in Simi Valley", SIGNALS, ANCHOR, IDENTITY) == ""
    assert kr.grounded("aura family dentistry", SIGNALS, ANCHOR) == ""      # a competitor
    assert kr.grounded("family dentist simi valley reviews", SIGNALS, ANCHOR) == ""


def test_choose_drops_inventions_and_falls_back_to_the_searched_core_phrase():
    plan = {"primary": "family dentist in Simi Valley",
            "secondary": ["family dental care in Simi Valley", "painless dentistry for kids",
                          "emergency dentist in Simi Valley"],
            "intent": "Pick a dentist.", "angle": "A checklist.", "must_cover": ["Checkups"],
            "gaps": ["No emergency care."]}
    r = kr.choose(lambda s, u: plan, "Family Dentist in Simi Valley", client=ANCHOR,
                  existing="The old post.", signals=SIGNALS, anchor=ANCHOR, identity=IDENTITY)
    # "family dentist in Simi Valley" is the client's own title: a post takes the phrase
    # that adds something to it.
    assert r.primary == "family dental care in Simi Valley"
    assert r.secondary == ("family dentist in Simi Valley",
                           "emergency dentist in Simi Valley")
    assert r.gaps == ("No emergency care.",) and "KEYWORD RESEARCH" in r.brief()
    fallback = kr.choose(lambda s, u: {}, "Choosing a Family Dentist in Simi Valley",
                         client=ANCHOR, existing="", signals=SIGNALS, anchor=ANCHOR)
    assert fallback.primary == "family dentist simi valley" and fallback.gaps == ()


def test_a_post_never_takes_the_homepage_head_term_as_its_primary():
    plan = {"primary": "family dentist in Simi Valley",
            "secondary": ["family dental care in Simi Valley", "emergency dentist in Simi Valley"]}
    r = kr.choose(lambda s, u: plan, "Family Dental Care", client=ANCHOR, existing="",
                  signals=SIGNALS, anchor=ANCHOR, identity=IDENTITY, homepage=IDENTITY)
    assert r.primary == "family dental care in Simi Valley"
    assert "family dentist in Simi Valley" in r.secondary


def test_autocomplete_is_asked_what_people_type_about_the_topic():
    seeds = kr.seeds("How to Choose the Right Family Dentist in Simi Valley", IDENTITY)
    assert seeds[0] == "family dentist simi valley" and "family dentist" in seeds
    # The topic's own lead-in and the questions people ask about the trade.
    assert {"how to choose the right family dentist", "what does a family dentist",
            "family dentist vs"} <= set(seeds)


def test_a_headline_is_not_a_keyword_unless_people_search_it():
    signals = {**SIGNALS, "google searches": [*SIGNALS["google searches"],
                                              "how to choose the right dentist for your family"],
               "client's existing post": ["How to Choose the Right Family Dentist in Simi Valley"]}
    plan = {"primary": "how to choose the right family dentist in Simi Valley",
            "secondary": ["how to choose the right dentist for your family"]}
    r = kr.choose(lambda s, u: plan, "Choosing a Dentist", client=ANCHOR, existing="",
                  signals=signals, anchor=ANCHOR, identity=IDENTITY)
    assert r.primary == "how to choose the right dentist for your family"
    assert r.secondary == ()
    w = object.__new__(ContentWriter)
    assert w._blog_limits(None, 1200, r.primary, [])[2] == {r.primary: 2}


def test_one_keyword_per_idea_and_a_distinct_primary_found_in_the_searches():
    signals = {**SIGNALS, "google searches": [
        *SIGNALS["google searches"], "family dentistry simi valley ca",
        "services offered by family dentistry clyde", "family dental services"]}
    plan = {"primary": "family dental care in Simi Valley",
            "secondary": ["family dentist in Simi Valley", "family dentistry in Simi Valley, CA"]}
    topic = "What Services Should You Expect From a Family Dentist?"
    r = kr.choose(lambda s, u: plan, topic, client=ANCHOR, existing="", signals=signals,
                  anchor=f"{topic} {ANCHOR}", identity=IDENTITY + " dentistry",
                  others=["need a family dentist schedule with dr aminov"])
    assert r.primary == "family dental services"          # not the competitor's line
    assert r.secondary == ("family dental care in Simi Valley",
                           "family dentist in Simi Valley")   # one of the two name variants


def test_a_direct_question_is_answered_under_a_heading_not_repeated_as_a_keyword():
    signals = {**SIGNALS, "google searches": [*SIGNALS["google searches"],
                                              "what does a family dentist do"]}
    plan = {"primary": "family dental care in Simi Valley",
            "secondary": ["what does a family dentist do"],
            "questions": ["what does a family dentist do"]}
    r = kr.choose(lambda s, u: plan, "Family Dental Care", client=ANCHOR, existing="",
                  signals=signals, anchor=ANCHOR, identity=IDENTITY)
    assert r.secondary == () and r.questions == ("what does a family dentist do",)
    assert "never as a section heading" in r.brief() and "FAQ entries" in r.brief()


def test_articles_in_one_request_do_not_share_a_primary():
    signals = {**SIGNALS, "google searches": [*SIGNALS["google searches"],
                                              "how to schedule a dentist appointment"]}
    plan = {"primary": "family dental care in Simi Valley",
            "secondary": ["how to schedule a dentist appointment"]}
    topic = "Need a Family Dentist? Schedule With Dr. Aminov"
    r = kr.choose(lambda s, u: plan, topic, client=ANCHOR, existing="", signals=signals,
                  anchor=f"{topic} {ANCHOR} Book your appointment today!", identity=IDENTITY,
                  others=["what services should you expect from a family dentist"])
    assert r.primary == "how to schedule a dentist appointment"
    assert "schedule family dentist" in kr.seeds(
        "Need a Family Dentist? Schedule With Dr. Aminov", IDENTITY,
        others=["what services should you expect from a family dentist"])


def test_a_keyword_counts_with_a_small_word_between_and_a_state_after_a_comma():
    from app.services.content import editorial
    text = ("We offer family dental care in Simi Valley, CA. Family dental carefully "
            "planned is not the keyword.")
    assert editorial.keyword_counts(text, ["family dental care simi valley ca",
                                           "family dental care"]) == {
        "family dental care simi valley ca": 1, "family dental care": 1}


def test_a_day_or_an_x_ray_is_not_a_name():
    from app.services.content import invariants
    text = "Call on Saturday. Digital X-ray images help. Medi-Cal is accepted."
    assert invariants.unknown_names(text, "Alamo Family Dentistry") == ["Medi-Cal"]
    # The full stop is the title's: an invented dentist is a name, the real one is known.
    assert invariants.unknown_names("Book with Dr. Patel.", "Dr. Dmitriy Aminov") == ["Patel"]
    assert invariants.unknown_names("Book with Dr. Dmitriy Aminov.", "Dr. Dmitriy Aminov") == []


# The client's site, read properly.

MENU = ["Home", "Dental Checkup Dental Implants Emergency Dentist Kid Friendly Dentist " * 3]
ADDRESS = "2780 Tapo Canyon Rd Simi Valley, CA 93063"
LINKS = [{"url": f"https://smile.com/simi-valley-ca/{slug}", "text": label} for slug, label in
         [("dental-checkup", "Dental Checkup"), ("emergency-dentist", "Emergency Dentist"),
          ("kid-friendly-dentist", "Kid Friendly Dentist"), ("family-dentist", "Family Dentist"),
          ("dental-implants", "Dental Implants")]] + [
    {"url": "https://smile.com/about/", "text": "About"},
    {"url": "https://smile.com/blog/need-a-family-dentist-in-simi-valley/", "text": "Post"}]


def fake_site(pages_read):
    def read_site(url, max_blocks=30):
        pages_read.append(url)
        if url.endswith("/in3"):
            return {"success": False}
        body = {"https://smile.com/": ["We care for families in Simi Valley."],
                "https://smile.com/blog/what-services-should-you-expect-from-a-family-dentist/":
                    ["Selecting the right family dentist keeps your household�s health on "
                     "track.", "Dr. Aminov explains every step."]}.get(url, ["A page."])
        return {"success": True, "url": url, "title": "Smile Family Dentistry",
                "description": "Family dentist in Simi Valley", "headings": ["Welcome"],
                "text_blocks": [ADDRESS, *MENU, *body], "links": LINKS}
    return read_site


def test_each_linked_post_is_read_whole_and_the_menus_are_dropped(monkeypatch):
    read = []
    monkeypatch.setattr(site_reader, "read_site", fake_site(read))
    w = writer(POSTS)
    pages = w._client_pages("What Services Should You Expect From a Family Dentist?")
    linked = pages["linked"]
    # The link had text typed straight after it; its parent is the post.
    assert linked["url"].endswith("/what-services-should-you-expect-from-a-family-dentist/")
    assert linked["text"] == ("Selecting the right family dentist keeps your household's "
                              "health on track. Dr. Aminov explains every step.")
    assert pages["home"]["text"] == "We care for families in Simi Valley."
    assert ADDRESS in pages["sitewide"] and "Emergency Dentist" in pages["labels"]
    # "simi-valley" is in every address; the rarer word picks the page. Posts are not
    # service pages.
    service = [p["url"] for label, p in pages["subpages"] if label == "Service page"]
    assert service[0] == "https://smile.com/simi-valley-ca/family-dentist"
    assert not any("/blog/" in u for u in service)
    first = writer(POSTS)._linked_page("How to Choose the Right Family Dentist in Simi Valley",
                                       "https://smile.com/")
    assert first.endswith("/how-to-choose-the-right-family-dentist-in-simi-valley/")
    # Each article is told about the others, so they do not share a primary keyword.
    assert [name for _, name in w._client_links("https://smile.com/")] == [
        "how to choose the right family dentist in simi valley",
        "what services should you expect from a family dentist"]


# The blog flow.

def test_a_blog_without_keywords_is_written_to_researched_ones(monkeypatch):
    w = writer(f"{POSTS}\n\nTHIS ARTICLE (1 of 2): Choosing a Family Dentist")
    research = kr.Research(primary="family dentist in Simi Valley",
                           secondary=("family dental care in Simi Valley",),
                           angle="A checklist.", searches=("a", "b"),
                           seen_in={"family dentist in Simi Valley": "google searches"})
    seen = {}
    monkeypatch.setattr(w, "_blog_evidence", lambda *a: ("EVIDENCE", {}, []))
    monkeypatch.setattr(w, "_research_keywords", lambda *a: research)
    monkeypatch.setattr(w, "_grounded_context", lambda brief, ev, **k: ev)
    monkeypatch.setattr(w, "_guidance_block", lambda *a: "")
    monkeypatch.setattr(w, "_client_pages", lambda topic="": {})

    def article(topic, brief, grounding, target, keywords, floor, request, ceiling, need, **k):
        seen.update(brief=brief, keywords=keywords, need=need)
        return "# Choosing a Family Dentist\n\nBody.", "Choosing a Family Dentist", None
    monkeypatch.setattr(w, "_simple_article", article)
    result, action = w._write_blog_post({"topic": "Choosing a Family Dentist"})
    assert seen["keywords"] == ["family dentist in Simi Valley",
                                "family dental care in Simi Valley"]
    assert seen["need"]["family dentist in Simi Valley"] == 2   # researched: twice
    assert "ANGLE: A checklist." in seen["brief"]
    assert result["keyword_research"]["primary"] == "family dentist in Simi Valley"
    assert action["article"]["notes"][0].startswith("Keywords researched (none were given)")


def test_founder_keywords_are_not_researched_over(monkeypatch):
    from tests.test_keyword_research import writer as make
    w = make(NCA)
    monkeypatch.setattr(w, "_blog_evidence", lambda *a: ("EVIDENCE", {}, []))
    monkeypatch.setattr(w, "_research_keywords", lambda *a: (_ for _ in ()).throw(
        AssertionError("must not research over the founder's keywords")))
    monkeypatch.setattr(w, "_grounded_context", lambda brief, ev, **k: ev)
    monkeypatch.setattr(w, "_guidance_block", lambda *a: "")
    got = {}
    monkeypatch.setattr(w, "_simple_article",
                        lambda *a, **k: got.update(keywords=a[4]) or ("# T\n\nB.", "T", None))
    w._write_blog_post({"topic": "What Do Homeowners Overlook Before a Tear-Down?",
                        "target_keyword": "demolition and excavation services",
                        "secondary_keywords": ["lot preparation services"]})
    assert got["keywords"] == ["demolition and excavation services", "lot preparation services"]
