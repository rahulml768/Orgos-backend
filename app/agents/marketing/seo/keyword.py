"""Keyword and content SEO - what people search for, and what the site says about it."""

from app.agents.marketing.seo.base import ScopedSeoSpecialist


class KeywordSeoSpecialist(ScopedSeoSpecialist):
    ROLE = "keyword_seo_specialist"
    LABEL = "Keyword & Content SEO Specialist"
    REMIT = ("You own what people search for and what the site says about it: keyword research "
             "and maps, SERPs and competitors, content gaps, topical authority, and the brief "
             "Blake writes an article from.")
    TOOLS = frozenset({
        "keyword_research", "keyword_map", "serp_analysis", "competitor_seo_analysis",
        "content_gap_analysis", "entity_analysis", "topical_authority_map",
        "content_brief_seo", "on_page_optimize", "optimize_content", "diagnose_content",
        "content_refresh_scan", "content_quality_report", "content_strategy_plan",
        "content_performance_report",
    })
