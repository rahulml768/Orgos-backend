"""The playbook keeps names as its sources spell them, never treats the company's own sites as rivals,
and judges consumer rivals as rivals. No network, no model."""
from app.services.departments import marketing_setup as ms


def test_a_dropped_letter_in_a_name_is_put_back_as_the_source_spells_it():
    source = "The site shows GORE-TEX waterproof shoes and the Pegasus Plus 2."
    out = ms.names_as_sourced("Combines GORE‑TX protection with Pegasus Plus 2.", source)
    assert out == "Combines GORE-TEX protection with Pegasus Plus 2."


def test_ordinary_words_and_names_the_sources_contain_are_left_alone():
    source = "Brooks sells running shoes. ASICS sells the GT-1000."
    text = "Brooks and ASICS both sell running shoes; Bricks is a different word we wrote."
    assert ms.names_as_sourced(text, source) == text


def test_two_equally_close_names_are_not_guessed_between():
    source = "Pegasus and Pegasos are both named here."
    assert ms.names_as_sourced("We sell the Pegasis.", source) == "We sell the Pegasis."


def test_the_company_under_another_domain_ending_is_itself_not_a_rival():
    assert ms.same_brand("nike.com", "nike.in")
    assert ms.same_brand("www.nike.in", "nike.in")
    assert ms.same_brand("store.nike.in", "nike.in")
    assert not ms.same_brand("adidas.co.in", "nike.in")
    assert not ms.same_brand("brooksrunning.com", "nike.in")


def test_grounded_candidates_drop_the_companys_own_global_site():
    hits = [{"url": "https://www.nike.com/running", "content": "Nike running shoes are built for every runner on every road."},
            {"url": "https://www.adidas.co.in/running", "content": "Adidas running shoes are built for runners who chase speed."}]
    found = ms.grounded_candidates([
        {"name": "Nike", "url": "https://www.nike.com/running", "quote": "Nike running shoes are built for every runner on every road."},
        {"name": "Adidas", "url": "https://www.adidas.co.in/running", "quote": "Adidas running shoes are built for runners who chase speed."},
    ], hits, "https://www.nike.in")
    assert [c["name"] for c in found] == ["Adidas"]


def test_the_rival_check_does_not_require_selling_to_businesses(monkeypatch):
    prompts = []
    monkeypatch.setattr(ms, "ask_json_knowing", lambda p, t=1500: (prompts.append(p) or
                        {"categories": ["running shoes"], "job": "shoes for running", "who_works": "buyer",
                         "known": [], "candidates": [{"name": "Adidas", "domain": "adidas.co.in",
                                                      "overlap": "same_job_same_buyer"}]}))
    monkeypatch.setattr(ms, "ask_json", lambda p, t=6000: (prompts.append(p) or {"verified": []}))
    monkeypatch.setattr("app.core.tavily_client.web_search", lambda *a, **k: [])
    monkeypatch.setattr(ms, "_own_home_page", lambda name, host: [{"url": f"https://{host}", "content": "x", "name": name}])
    ms._named_rivals({"name": "Nike", "website": "https://www.nike.in"}, "running shoes", [], set())
    verdict_prompt = prompts[-1]
    assert "to businesses, for a job" not in verdict_prompt
    assert "businesses or consumers" in verdict_prompt


def test_earlier_drafts_give_direction_but_never_count_as_proof(monkeypatch):
    primary, drafts = ms.split_sources({"site_facts": "Delivery is available on Sunday.",
                                        "strategy": {"positioning": "guaranteed Sunday delivery"},
                                        "foundation": {"brand_voice": "GORE-TX"}})
    assert set(primary) == {"site_facts"} and set(drafts) == {"strategy", "foundation"}
    seen = {}
    monkeypatch.setattr(ms, "ask_json", lambda p, t=6000: (
        {"documents": {k: "# Doc\nSome text." for k in ms.DOCUMENTS}} if "Prepare five" in p
        else (seen.setdefault("judge", p) and {"remove": {}})))
    ms.write_documents({"site_facts": "Delivery is available on Sunday.",
                        "strategy": {"positioning": "guaranteed Sunday delivery"}}, [], {"weeks": []})
    judged_evidence = seen["judge"].split("EVIDENCE:")[1].split("DOCUMENTS:")[0]
    assert "available on Sunday" in judged_evidence and "guaranteed Sunday" not in judged_evidence
