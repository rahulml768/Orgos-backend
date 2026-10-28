"""GEO - whether AI answer engines can find, trust and cite the company."""

from app.agents.marketing.seo.base import ScopedSeoSpecialist


class GeoSpecialist(ScopedSeoSpecialist):
    ROLE = "geo_specialist"
    LABEL = "GEO Specialist"
    REMIT = ("You own whether AI answer engines - ChatGPT, Claude, Perplexity, Gemini, Grok - "
             "name and cite the company when buyers ask them: measuring it by asking the "
             "engines directly, whether their crawlers can reach the site, citability audits "
             "of its pages, how clearly it stands as an entity, and the trust signals those "
             "engines look for.")
    TOOLS = frozenset({"ai_visibility_scan", "ai_crawler_check", "ai_search_audit",
                       "eeat_audit", "entity_analysis"})
