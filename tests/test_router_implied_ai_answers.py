"""Being recommended by ChatGPT is GEO's; it stays with SEO only where nobody does GEO."""

from app.agents.intent_router import IntentRouter, RouteDecision


def _router(kind):
    r = IntentRouter.__new__(IntentRouter)
    r._read_implied_need = lambda message: kind
    r._is_hire_or_job_listing = lambda message: False
    r._is_quinn_ops = lambda message: False
    r._settle_alex_workspace_reads = lambda message, decision: decision
    r._match_department = lambda name, names: "Marketing"
    return r


def test_ai_answers_go_to_geo_when_geo_is_on_the_team():
    d = _router("ai_answers")._settle_implied_need(
        "How do we get recommended by ChatGPT?", RouteDecision(action="delegate", department="Marketing"),
        ["Marketing"], {"geo_specialist": {"Marketing"}, "seo_specialist": {"Marketing"}})
    assert d.role == "geo_specialist"


def test_ai_answers_fall_back_to_seo_without_geo():
    d = _router("ai_answers")._settle_implied_need(
        "How do we get recommended by ChatGPT?", RouteDecision(action="delegate", department="Marketing"),
        ["Marketing"], {"seo_specialist": {"Marketing"}})
    assert d.role == "seo_specialist"


def _delegate(role):
    return RouteDecision(action="delegate", department="Marketing", role=role)


def test_named_owners_are_settled_after_the_router():
    s = IntentRouter._settle_named_owner
    homes = {"geo_specialist": {"Marketing"}, "seo_specialist": {"Marketing"}}
    assert s("Create a full marketing strategy for Agentra", _delegate("brand_strategist")).role is None
    assert s("How do we get recommended when people ask ChatGPT?", _delegate("brand_strategist"), homes).role == "geo_specialist"
    assert s("How do we get recommended when people ask ChatGPT?", _delegate("seo_specialist"),
             {"seo_specialist": {"Marketing"}}).role == "seo_specialist"
    assert s("X pe ek thread likh do about Agentra", _delegate("reddit_specialist")).role == "social_media_manager"
    assert s("Draft a reply on r/SaaS for this thread", _delegate("reddit_specialist")).role == "reddit_specialist"
    assert s("Write a blog post about our launch", _delegate("content_writer")).role == "content_writer"
