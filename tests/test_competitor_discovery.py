"""Competitor discovery: search the way a buyer's competitors describe themselves, let the model
judge each page as a fixed choice, and keep only what is genuinely on a company's own page."""
import pytest

from app.services.departments import marketing_setup as setup

PAGE = ("### Hire AI employees\n\nAn AI employee is a role‑based digital worker designed to handle real "
        "business tasks. It operates inside your tools – and follows your workflows.")


# -- the quote check: punctuation may differ, the sentence may not -------------------------------

def test_a_quote_survives_typographic_changes_to_dashes_ellipses_and_markdown():
    quote = ("An AI employee is a role-based digital worker designed to handle real business tasks… "
             "It operates inside your tools - and follows your workflows.")
    assert setup.quote_is_on_page(quote, PAGE)


def test_a_quote_that_is_not_on_the_page_is_rejected():
    assert not setup.quote_is_on_page("Our platform guarantees a 40% rise in revenue within a month.", PAGE)


def test_a_fragment_too_short_to_prove_anything_is_rejected():
    assert not setup.quote_is_on_page("AI employee", PAGE)


def test_every_stretch_of_a_cut_quote_must_be_on_the_page():
    quote = "An AI employee is a role-based digital worker designed to handle real business tasks... and also sells insurance."
    assert not setup.quote_is_on_page(quote, PAGE)


# -- discover: plan the searches, judge each page, keep company home pages only -------------------

COMPANY = {"name": "Acme", "website": "https://acme.example", "industry": "Software",
           "description": "Acme sells AI employees to small companies."}


def _hit(url, text):
    return {"url": url, "title": url, "content": text}


def _run(monkeypatch, hits_by_query, model_candidates):
    asked, searched = [], []

    def ask_json(prompt, tokens=6000):
        asked.append(prompt)
        if "web search queries" in prompt:
            return {"job": "staff a team with AI", "queries": list(hits_by_query)}
        return {"candidates": model_candidates}

    def web_search(query, max_results=5, **kw):
        searched.append((query, kw.get("depth")))
        return hits_by_query.get(query, [])

    monkeypatch.setattr(setup, "ask_json", ask_json)
    monkeypatch.setattr("app.core.tavily_client.web_search", web_search)
    return setup.discover(COMPANY), asked, searched


def test_each_planned_query_is_searched_cheaply_and_the_results_are_pooled(monkeypatch):
    rival = _hit("https://rival.example", "Rival hires AI employees for your team and runs real business tasks.")
    other = _hit("https://other.example", "Other builds AI staff for marketing teams and agencies everywhere.")
    out, _, searched = _run(monkeypatch, {"AI employees platform": [rival], "AI staff for marketing": [other, rival]},
        [{"name": "Rival", "url": rival["url"], "page_kind": "company_home", "overlap": "same_job_same_buyer",
          "quote": rival["content"], "reason": "same buyer"},
         {"name": "Other", "url": other["url"], "page_kind": "company_home", "overlap": "same_job_other_buyer",
          "quote": other["content"], "reason": "same job"}])
    assert [q for q, _ in searched] == ["AI employees platform", "AI staff for marketing"]
    assert {d for _, d in searched} == {"basic"}                     # breadth searches do not pay for depth
    assert [c["name"] for c in out] == ["Rival", "Other"]            # same buyer first, then the other buyer


def test_articles_adjacent_companies_and_pages_ever_called_a_list_are_dropped(monkeypatch):
    good = _hit("https://rival.example", "Rival hires AI employees for your team and runs real business tasks.")
    blog = _hit("https://blog.example/best-ai-employees", "The ten best AI employees platforms for your company in 2026.")
    adj = _hit("https://adjacent.example", "Adjacent routes support tickets to the right engineer in your company.")
    def cand(h, kind, overlap, name):
        return {"name": name, "url": h["url"], "page_kind": kind, "overlap": overlap, "quote": h["content"], "reason": "x"}
    out, _, _ = _run(monkeypatch, {"AI employees platform": [good, blog, adj]}, [
        cand(good, "company_home", "same_job_same_buyer", "Rival"),
        cand(blog, "list_or_blog", "same_job_same_buyer", "Blog"),
        cand(blog, "company_home", "same_job_same_buyer", "Blog again"),       # listed twice, once as a list
        cand(adj, "company_home", "adjacent", "Adjacent"),
    ])
    assert [c["name"] for c in out] == ["Rival"]


def test_a_company_the_search_never_returned_is_not_kept(monkeypatch):
    real = _hit("https://rival.example", "Rival hires AI employees for your team and runs real business tasks.")
    out, _, _ = _run(monkeypatch, {"AI employees platform": [real]}, [
        {"name": "Invented", "url": "https://invented.example", "page_kind": "company_home",
         "overlap": "same_job_same_buyer", "quote": real["content"], "reason": "x"}])
    assert out == []


def test_if_planning_the_queries_fails_the_old_single_search_still_runs(monkeypatch):
    searched = []
    def ask_json(prompt, tokens=6000):
        if "web search queries" in prompt:
            raise RuntimeError("model down")
        return {"candidates": []}
    monkeypatch.setattr(setup, "ask_json", ask_json)
    monkeypatch.setattr("app.core.tavily_client.web_search",
                        lambda q, max_results=5, **kw: searched.append(q) or [])
    assert setup.discover(COMPANY) == []
    assert len(searched) == 1 and "competing products alternatives" in searched[0]
