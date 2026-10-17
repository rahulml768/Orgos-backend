"""Technical SEO - can the site be crawled, read and trusted."""

from app.agents.marketing.seo.base import ScopedSeoSpecialist


class TechnicalSeoSpecialist(ScopedSeoSpecialist):
    ROLE = "technical_seo_specialist"
    LABEL = "Technical SEO Specialist"
    REMIT = ("You own whether the site can be crawled, rendered, read and indexed: audits, "
             "speed and structure, internal links and structured data.")
    TOOLS = frozenset({
        "site_audit", "seo_audit_deep_dive", "technical_seo_audit", "ecommerce_seo_audit",
        "internal_link_map", "generate_schema", "search_console_report",
    })
