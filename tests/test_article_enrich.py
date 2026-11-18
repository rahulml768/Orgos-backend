"""An article's links go only to pages the site has and sources the research read, on its own words;
the pages that rank for the topic are read for what the draft leaves out; a table is whole."""

from app.services.content.enrich import (
    GapCheck,
    SitePage,
    Source,
    link_article,
    sources_from,
    tables,
)
from app.services.content.enrich import site_pages as sp
from app.services.content.enrich.markdown_links import links, place, plain, unlink

ARTICLE = (
    "# Turning a brief into a plan\n\n"
    "Most agencies lose the first day of a project to setup.\n\n"
    "## Standardise the intake\n\n"
    "A one-page intake brief lists the deliverables, the approvers and the dates for each milestone.\n\n"
    "Research on project handoffs found that unclear requirements cause most delays in agency work.\n\n"
    "## Give clients one place\n\n"
    "A client portal keeps approvals out of the inbox.\n\n"
    "Start at ourco.example.")

PAGES = [SitePage("https://ourco.example/features/client-portal", "Client portal", nav=True),
         SitePage("https://ourco.example/blog/intake-brief-template", "intake brief template")]
SOURCES = [Source("https://research.example/handoffs", "Why handoffs fail",
                  "A survey of agency teams found unclear requirements cause most project delays.")]


def test_a_link_goes_on_the_exact_words_in_prose_never_a_heading_a_table_or_bold():
    md = "## Client portal\n\n| Client portal | yes |\n\nA **client portal here** and a client portal there."
    out, paragraph = place(md, "client portal", "https://x.example/p")
    assert out.endswith("and a [client portal](https://x.example/p) there.")
    assert out.startswith("## Client portal\n\n| Client portal |")
    assert plain(paragraph) == "A **client portal here** and a client portal there."
    assert place(md, "not in the text", "https://x.example/p") is None
    assert place(md, "portal", "https://x.example/p") is None      # one word is not an anchor


def test_links_the_writer_invented_lose_their_address_and_keep_their_words():
    md = "See [our pricing](https://ourco.example/pricing) or [the home page](https://ourco.example/)."
    out, removed = unlink(md, lambda u: u.endswith(".example/"))
    assert out == "See our pricing or [the home page](https://ourco.example/)."
    assert removed == ["https://ourco.example/pricing"]
    assert plain(out) == "See our pricing or the home page."


def test_the_linker_places_what_it_can_check_and_lists_the_sources_it_cited():
    asked = {}

    def ask(system, user):
        asked["user"] = user
        return {"links": [
            {"id": "P1", "anchor": "client portal"},
            {"id": "P2", "anchor": "one-page intake brief"},
            {"id": "S1", "anchor": "unclear requirements cause most delays"},
            {"id": "P9", "anchor": "first day"},                       # no such page
            {"id": "P1", "anchor": "approvals"},                       # the same page twice
        ], "sources_heading": "Sources"}

    out = link_article(ARTICLE + " [Pricing](https://ourco.example/pricing)", ask=ask, pages=PAGES,
                       sources=SOURCES, own_host="https://ourco.example")
    assert "A [client portal](https://ourco.example/features/client-portal) keeps" in out.text
    assert "[one-page intake brief](https://ourco.example/blog/intake-brief-template)" in out.text
    assert "[unclear requirements cause most delays](https://research.example/handoffs)" in out.text
    assert out.text.rstrip().endswith("## Sources\n\n- [Why handoffs fail](https://research.example/handoffs)")
    assert len(out.internal) == 2 and out.cited == ("https://research.example/handoffs",)
    # A page the site does not list is a link that may 404: its words stay, the address goes.
    assert out.removed == ("https://ourco.example/pricing",) and "Pricing" in out.text
    assert "/features/client-portal" in asked["user"] and "research.example" in asked["user"]


def test_a_citation_on_a_sentence_its_source_does_not_discuss_is_not_placed():
    off = [Source("https://research.example/x", "Office plants", "Plants improve air quality in offices.")]
    out = link_article(ARTICLE, ask=lambda s, u: {"links": [{"id": "S1", "anchor": "client portal"}]},
                       sources=off)
    assert out.cited == () and "## Sources" not in out.text and links(out.text) == []


def test_without_pages_or_sources_or_a_model_the_article_keeps_its_words():
    def broken(system, user):
        raise RuntimeError("down")
    assert link_article(ARTICLE, ask=broken, pages=PAGES).text == ARTICLE
    assert link_article(ARTICLE, ask=broken).text == ARTICLE


def test_sources_never_include_the_site_itself_its_subdomains_or_a_rival():
    results = [{"url": "https://ourco.example/blog/a", "title": "Ours", "content": "x"},
               {"url": "https://help.ourco.example/b", "title": "Ours too", "content": "x"},
               {"url": "https://rival.example/c", "title": "Rival", "content": "x"},
               {"url": "https://research.example/d", "title": "Study [2024]", "content": "found"},
               {"url": "https://research.example/d/", "title": "Same page", "content": "found"},
               "not a result"]
    found = sources_from(results, exclude_hosts=["https://www.ourco.example", "rival.example"])
    assert [s.url for s in found] == ["https://research.example/d"]
    assert found[0].title == "Study (2024)"      # brackets would break the markdown link


def test_site_pages_are_the_homepage_links_then_the_sitemap_pages_on_the_topic(monkeypatch):
    import app.services.analytics.site_reader as sr
    sp._cache.clear()
    monkeypatch.setattr(sr, "read_site", lambda url, **k: {"success": True, "url": "https://www.ourco.example/",
        "links": [{"url": "/features/client-portal", "text": "Client portal"},
                  {"url": "https://ourco.example/privacy-policy", "text": "Privacy"},
                  {"url": "https://other.example/x", "text": "Elsewhere"}]})
    bodies = {"https://www.ourco.example/robots.txt": "Sitemap: https://www.ourco.example/sitemap.xml",
              "https://www.ourco.example/sitemap.xml":
                  "<urlset><url><loc>https://ourco.example/blog/client-brief-template</loc></url>"
                  "<url><loc>https://ourco.example/blog/office-plants</loc></url>"
                  "<url><loc>https://ourco.example/brochure.pdf</loc></url></urlset>"}
    monkeypatch.setattr(sp, "_fetch", lambda url: bodies.get(url, ""))
    pages = sp.linkable_pages("https://www.ourco.example", "How agencies plan a client brief")
    assert [p.url for p in pages] == ["https://www.ourco.example/features/client-portal",
                                      "https://ourco.example/blog/client-brief-template"]
    assert pages[0].nav and pages[1].title == "client brief template"
    monkeypatch.setattr(sr, "read_site", lambda url, **k: (_ for _ in ()).throw(AssertionError("read twice")))
    assert sp.linkable_pages("ourco.example", "client brief")       # kept, not read again


def test_a_gap_most_ranking_pages_share_goes_back_once_and_is_then_only_rechecked():
    calls = []

    def ask(system, user):
        calls.append(system)
        if len(calls) == 1:
            return {"missing": [{"subtopic": "change requests after kickoff", "pages": [1, 2]},
                                {"subtopic": "one page's own angle", "pages": [3]},
                                {"subtopic": "x", "pages": [1, 2]}]}
        return {"missing": [] if len(calls) > 2 else [1]}

    check = GapCheck([["Intake", "Handling change requests"], ["Change requests", "Approvals"],
                      ["Our product tour"]], ask=ask)
    first = check("# Draft")
    assert len(first) == 1 and '"change requests after kickoff"' in first[0]
    assert check("# Draft 2") == first and check("# Draft 3") == []
    assert "now covers" in calls[1] and len(calls) == 3


def test_with_fewer_than_two_ranking_pages_or_no_model_there_is_no_gap():
    assert GapCheck([["One page"]], ask=lambda s, u: {"missing": [{"subtopic": "a b", "pages": [1, 2]}]})("x") == []

    def broken(system, user):
        raise RuntimeError("down")
    check = GapCheck([["A"], ["B"]], ask=broken)
    assert check("x") == [] and check.gaps == []


def test_a_table_must_be_whole_and_one():
    good = "Intro.\n\n| Stage | Owner |\n|---|---|\n| Intake | Account lead |\n| Plan | Delivery lead |\n\nEnd."
    assert tables.faults(good) == []
    no_divider = "| Stage | Owner |\n| Intake | Account lead |"
    assert "not a complete markdown table" in tables.faults(no_divider)[0]
    ragged = "| Stage | Owner |\n|---|---|\n| Intake |"
    assert "give every row 2 cells" in tables.faults(ragged)[0]
    assert any("2 tables" in f for f in tables.faults(good + "\n\n" + good))
    assert "never a table of the company's features" in tables.BRIEF


def test_a_word_opening_a_table_cell_is_not_a_name():
    from app.services.content.invariants import unknown_names
    table = "| Stage | What to check |\n|---|---|\n| Intake | Maintain one brief |\n| Plan | Explicit owners |"
    assert unknown_names(table, "stage intake plan") == []
    assert unknown_names("| Intake | Ask Priya first |", "intake") == ["Priya"]


def test_the_quality_gate_runs_the_extra_checks_on_each_draft():
    from types import SimpleNamespace

    from app.agents.marketing.content_writer import ContentWriter
    from app.services.content.draft_loop import Check
    w = ContentWriter.__new__(ContentWriter)
    w._our_facts = lambda: ""
    w._check_copy = lambda md, **k: Check()
    w._coach_prompt = lambda brief, md, found: {"mode": "edit", "prompt": "Fix: " + " ".join(found.blocking)}
    w._revise_copy = lambda prompt, md, brief, material, keywords: "# Fixed table"
    w._request_text = lambda: ""
    w._save_writing_lesson = lambda lesson: None
    w._quality = SimpleNamespace(grammar_check=lambda t: {"status": "unverified"})
    w._detector_pass = lambda text, keywords: (text, {})
    w._gate_report = lambda *a, **k: {}
    seen = []
    extra = lambda md: seen.append(md) or ([] if "Fixed" in md else ["Mend the table."])
    out = w._quality_gate(write=lambda e: "# Draft", material="M", expect_faq=True, extra_checks=(extra,))
    assert out[0] == "# Fixed table" and seen == ["# Draft", "# Fixed table"]


def test_the_contextual_search_rows_reach_the_article_and_its_text_stays_the_evidence():
    """The contextual search gives its results as text and the same results as rows; read as text
    only, no article could cite a source and the study of what ranks never ran."""
    from app.agents.marketing.content_writer import ContentWriter
    w = ContentWriter.__new__(ContentWriter)
    w.company_id = "co"
    w._task_targets_foreign_site = lambda: False
    asked = []

    class Search:
        def search(self, cid, query, max_results=4, **k):
            asked.append(k)
            return {"results": "1. Study | research.example\n   Source: https://research.example/d",
                    "items": [{"title": "Study", "url": "https://research.example/d", "content": "found"}]}

    w._search = Search()
    assert w._search_results("q", max_results=3) == [
        {"title": "Study", "url": "https://research.example/d", "content": "found"}]
    assert w._search_web("q").startswith("1. Study | research.example")
    # What ranks is read for the keyword as typed, not with our industry added to it.
    w._search_results("q", factual=True)
    assert asked == [{}, {}, {"factual": True}]


def test_a_homepage_page_needs_no_shared_word_but_a_sitemap_page_does():
    md = "# T\n\nThe Starter plan costs less than a second tool.\n\nThe brief becomes subtasks in seconds."
    pages = [SitePage("https://ourco.example/pricing", "Pricing", nav=True),
             SitePage("https://ourco.example/blog/office-plants", "office plants")]
    out = link_article(md, ask=lambda s, u: {"links": [{"id": "P1", "anchor": "The Starter plan"},
                                                      {"id": "P2", "anchor": "becomes subtasks"}]}, pages=pages)
    assert out.internal == ("https://ourco.example/pricing",)


def test_no_source_is_cited_on_a_paragraph_about_the_company_and_titles_lose_the_site_name():
    md = ("# T\n\nIn Our Co, a lead pastes the client brief and the subtasks appear with owners.\n\n"
          "Teams that paste the client brief into one tool see the subtasks appear with owners.")
    src = [Source("https://research.example/a", "Brief to plan",
                  "Paste the client brief and the subtasks appear with owners and dates.")]
    ask = lambda s, u: {"links": [{"id": "S1", "anchor": "pastes the client brief"},
                                  {"id": "S1", "anchor": "paste the client brief"}]}
    out = link_article(md, ask=ask, sources=src, own_name="Our Co")
    assert out.cited == ("https://research.example/a",)
    assert "In Our Co, a lead pastes the client brief and" in out.text      # left unlinked
    found = sources_from([{"url": "https://research.example/b",
                           "title": "Creative Production Workflow: Brief to Delivery | Example Site"}])
    assert found[0].title == "Creative Production Workflow: Brief to Delivery"
