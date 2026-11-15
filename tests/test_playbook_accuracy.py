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
    judged_evidence = seen["judge"].split("EVIDENCE:")[1].split("DOCUMENT:")[0]
    assert "available on Sunday" in judged_evidence and "guaranteed Sunday" not in judged_evidence


def test_tech_signals_are_what_the_scan_found_never_the_models_filler():
    doc = "# Product Information\n## Key Features\n1. A\n## Tech Signals\n- Free shipping is offered.\n## Primary CTA\nShop"
    out = ms.tech_signals_section(doc, [])
    assert "## Tech Signals\nNot read from the site" in out and "Free shipping" not in out and "## Primary CTA" in out
    assert "- Uses Google Tag Manager" in ms.tech_signals_section(doc, ["Uses Google Tag Manager"])


def test_every_document_is_checked_even_when_together_they_are_long(monkeypatch):
    checked = []
    def judge(prompt, tokens=6000):
        checked.append(prompt.split("DOCUMENT:")[1])
        return {"fix": {}}
    monkeypatch.setattr(ms, "ask_json", judge)
    docs = {k: f"{k} " + "word " * 1500 for k in ms.DOCUMENTS}     # ~7,500 characters each
    ms.remove_unsupported(docs, {})
    assert len(checked) == 5 and all(any(k in c for c in checked) for k in ms.DOCUMENTS)


def test_one_name_cased_two_ways_in_the_sources_still_corrects_a_slip():
    source = "Shop GORE-TEX shoes. Gore-Tex keeps you dry. GORE-TEX again."
    assert ms.names_as_sourced("Our GORE-TX range.", source) == "Our GORE-TEX range."


def test_each_claim_gets_a_named_verdict_and_only_overstated_or_unsourced_ones_change(monkeypatch):
    doc = {"product_information": "| Free shipping on all orders |\n- Sunday delivery is guaranteed (site fact).\n- Pegasus Plus 2 is listed."}
    monkeypatch.setattr(ms, "ask_json", lambda *a, **k: {"claims": [
        {"text": "Free shipping on all orders", "verdict": "stronger_than_source", "rewrite": "Free shipping on the online store"},
        {"text": "Sunday delivery is guaranteed (site fact).", "verdict": "stronger_than_source", "rewrite": "Sunday delivery is available."},
        {"text": "Pegasus Plus 2 is listed.", "verdict": "stated", "rewrite": "should not be used"}]})
    out = ms.remove_unsupported(doc, {})["product_information"]
    assert "Free shipping on the online store" in out and "Sunday delivery is available." in out
    assert "Pegasus Plus 2 is listed." in out and "should not be used" not in out


def test_a_rewritten_bullet_keeps_its_label_and_repeated_asks_collapse(monkeypatch):
    doc = {"competitor_analysis": "- **Who it is for**: Every runner on earth, always.\n- **Pain**: Wet feet every single day.\n- **Stage**: Buying this week for sure.\n- end"}
    monkeypatch.setattr(ms, "ask_json", lambda *a, **k: {"claims": [
        {"text": "- **Who it is for**: Every runner on earth, always.", "verdict": "stronger_than_source", "rewrite": "Runners in wet weather."},
        {"text": "- **Pain**: Wet feet every single day.", "verdict": "not_in_source", "kind": "hard", "rewrite": ""},
        {"text": "- **Stage**: Buying this week for sure.", "verdict": "not_in_source", "kind": "hard", "rewrite": ""}]})
    out = ms.remove_unsupported(doc, {})["competitor_analysis"]
    assert out.startswith("- **Who it is for**: Runners in wet weather.")
    assert out.count("Needs your input") == 1 and out.endswith("- end")


def test_a_description_the_checker_cannot_resource_is_left_not_blanked(monkeypatch):
    doc = {"competitor_analysis": "| On | Active runners and lifestyle shoppers | not on page |"}
    monkeypatch.setattr(ms, "ask_json", lambda *a, **k: {"claims": [
        {"text": "Active runners and lifestyle shoppers", "verdict": "not_in_source", "kind": "soft", "rewrite": ""}]})
    assert ms.remove_unsupported(doc, {}) == doc


def test_a_stored_record_is_corrected_field_by_field(monkeypatch):
    record = {"company_positioning": "Nike is the premier destination for performance footwear.",
              "objections": [{"objection": "Delivery?", "response": "Free shipping with guaranteed Sunday delivery."}],
              "taglines": ["Run dry, run fast."]}
    monkeypatch.setattr(ms, "ask_json", lambda *a, **k: {"claims": [
        {"text": "- Nike is the premier destination for performance footwear.", "verdict": "stronger_than_source",
         "kind": "soft", "rewrite": "Nike sells performance footwear online."},
        {"text": "Free shipping with guaranteed Sunday delivery.", "verdict": "stronger_than_source",
         "kind": "hard", "rewrite": "Free shipping, with Sunday delivery available."}]})
    out = ms.check_fields(record, {})
    assert out["company_positioning"] == "Nike sells performance footwear online."
    assert out["objections"][0]["response"] == "Free shipping, with Sunday delivery available."
    assert out["taglines"] == ["Run dry, run fast."]


def test_the_plan_is_planned_from_sources_with_drafts_marked(monkeypatch):
    from app.services.company import growth_plan_service as g
    seen = {}

    class R:
        class _C:
            class message:
                content = '{"weeks": []}'
        choices = [_C]

    monkeypatch.setattr("app.agents.ceo.agent._llm_call_resilient", lambda **kw: (seen.setdefault("p", kw["messages"][0]["content"]), R)[1])
    g._plan({"site_facts": "Delivery is available on Sunday.", "strategy": {"x": "guaranteed delivery"}})
    assert '"our_earlier_drafts"' in seen["p"] and "Today is" in seen["p"]


def test_an_objection_left_without_an_answer_is_dropped_not_kept_empty(monkeypatch):
    record = {"objections": [{"objection": "Authentic?", "response": "Nike's global brand guarantees authenticity."},
                             {"objection": "Delivery?", "response": "Free shipping with Sunday delivery available."}]}
    monkeypatch.setattr(ms, "ask_json", lambda *a, **k: {"claims": [
        {"text": "Nike's global brand guarantees authenticity.", "verdict": "not_in_source", "kind": "hard", "rewrite": ""}]})
    assert ms.check_fields(record, {})["objections"] == [record["objections"][1]]


def test_a_rival_confirmed_only_from_a_bot_check_or_corporate_page_is_not_kept(monkeypatch):
    monkeypatch.setattr(ms, "ask_json_knowing", lambda p, t=1500: {
        "categories": ["running shoes"], "job": "shoes for running", "who_works": "buyer", "known": [],
        "candidates": [{"name": "Adidas", "domain": "adidas.com", "overlap": "same_job_same_buyer"},
                       {"name": "Puma", "domain": "puma.com", "overlap": "same_job_same_buyer"}]})
    monkeypatch.setattr(ms, "ask_json", lambda p, t=6000: {"verified": [
        {"name": "Adidas", "url": "https://adidas.com", "page_shows": "something_else", "same_job": True, "quote": "q"},
        {"name": "Puma", "url": "https://puma.com", "page_shows": "what_they_sell", "same_job": True, "quote": "q"}]})
    monkeypatch.setattr("app.core.tavily_client.web_search", lambda *a, **k: [])
    monkeypatch.setattr(ms, "_own_home_page", lambda name, host: [{"url": f"https://{host}", "content": "x", "name": name}])
    chosen, _ = ms._named_rivals({"name": "Nike", "website": "https://www.nike.in"}, "running shoes", [], set())
    assert [c["name"] for c in chosen] == ["Puma"]


def test_an_unsourced_table_cell_says_not_confirmed_never_a_raw_ask(monkeypatch):
    doc = {"competitor_analysis": "| HOKA | Waterproof shoes | Rs 14,999 for the Clifton range | Waterproof |\n\n## Unknowns\n- a\n"}
    monkeypatch.setattr(ms, "ask_json", lambda *a, **k: {"claims": [
        {"text": "Rs 14,999 for the Clifton range", "verdict": "not_in_source", "kind": "hard", "rewrite": ""}]})
    out = ms.remove_unsupported(doc, {})["competitor_analysis"]
    assert "| Not confirmed |" in out and "Needs your input" not in out


def test_asks_followed_by_a_stray_full_stop_still_collapse():
    text = "- _Needs your input: not recorded yet._.\n- _Needs your input: not recorded yet._.\n- real line"
    assert ms._one_ask_per_run(text).count("Needs your input") == 1


def test_each_rival_gains_up_to_two_more_of_its_own_pages_and_nothing_from_elsewhere(monkeypatch):
    hits = [{"url": "https://www.adidas.co.in/running", "content": "same page"},
            {"url": "https://www.adidas.co.in/ultraboost", "content": "Ultraboost 5  Rs 17,999"},
            {"url": "https://reviews.example/adidas", "content": "a review site"},
            {"url": "https://shop.adidas.co.in/sale", "content": "Sale from Rs 2,999"},
            {"url": "https://www.adidas.co.in/x", "content": "a third page"}]
    monkeypatch.setattr("app.core.tavily_client.web_search", lambda *a, **k: hits)
    out = ms.with_more_pages([{"name": "Adidas", "url": "https://www.adidas.co.in/running"}])
    assert [m["url"] for m in out[0]["more_pages"]] == ["https://www.adidas.co.in/ultraboost", "https://shop.adidas.co.in/sale"]
    assert out[0]["more_pages"][0]["content"] == "Ultraboost 5 Rs 17,999"


def test_a_rival_whose_search_fails_is_kept_as_it_was(monkeypatch):
    def boom(*a, **k): raise RuntimeError("432")
    monkeypatch.setattr("app.core.tavily_client.web_search", boom)
    rival = {"name": "Puma", "url": "https://in.puma.com/in/en"}
    assert ms.with_more_pages([rival]) == [rival]


def test_the_market_named_by_the_query_planner_goes_into_every_search_of_that_discovery(monkeypatch):
    calls = []
    monkeypatch.setattr("app.core.tavily_client.web_search", lambda q, **k: calls.append(k.get("country")) or [])
    monkeypatch.setattr(ms, "ask_json", lambda p, t=6000: {"job": "shoes", "country": "india", "queries": ["running shoes india online"]})
    monkeypatch.setattr(ms, "_named_rivals", lambda *a, **k: ([], []))
    ms.discover({"name": "Nike", "website": "https://www.nike.in", "description": "Shoes, clothing and gear."})
    assert calls and set(calls) == {"india"}
    ms._MARKET.set("")
    calls.clear()
    ms._search("anything")
    assert calls == [None]


def test_the_companys_own_facts_reach_the_checker_however_much_rival_text_there_is(monkeypatch):
    seen = []
    monkeypatch.setattr(ms, "ask_json", lambda p, t=6000: (
        {"documents": {k: "# Doc\nSome text." for k in ms.DOCUMENTS}} if "Prepare five" in p
        else (seen.append(p) or {"claims": []})))
    rivals = [{"name": f"R{i}", "url": f"https://r{i}.example", "quote": "q",
               "page_excerpt": "x" * 1500, "more_pages": [{"url": "u", "content": "y" * 1000}] * 2} for i in range(6)]
    ms.write_documents({"site_facts": "Guarantees: NOT STATED"}, rivals, {"weeks": []})
    assert seen and all("Guarantees: NOT STATED" in p.split("DOCUMENT:")[0] for p in seen)
