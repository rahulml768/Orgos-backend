"""
Agent registry - maps a node's role to its agent class.

Resolution is dynamic: a role with a specialised class (e.g. marketing_director
-> MarketingDirector) uses it; everything else falls back to the generic
EmployeeAgent. New department agents register here as we build them out, one by
one. No agent personas are hardcoded - only the *capabilities* differ by class.
"""

from app.agents.base import EmployeeAgent
from app.agents.marketing.director import MarketingDirector
from app.agents.marketing.research_analyst import ResearchAnalyst
from app.agents.marketing.campaign_manager import CampaignManager
from app.agents.marketing.meta_ads_manager import MetaAdsManager
from app.agents.marketing.google_ads_manager import GoogleAdsManager
from app.agents.marketing.seo_specialist import SeoSpecialist
from app.agents.marketing.demand_gen_specialist import DemandGenSpecialist
from app.agents.marketing.marketing_analyst import MarketingAnalyst
from app.agents.marketing.content_writer import ContentWriter
from app.agents.marketing.brand_voice_specialist import BrandVoiceSpecialist
from app.agents.marketing.brand_strategist import BrandStrategist
from app.agents.marketing.email_marketing_manager import EmailMarketingManager
from app.agents.marketing.account_manager import AccountManager
from app.agents.marketing.social_media_manager import SocialMediaManager
from app.agents.marketing.social.instagram import InstagramSpecialist
from app.agents.marketing.social.linkedin import LinkedInSpecialist
from app.agents.marketing.social.twitter import TwitterSpecialist
from app.agents.marketing.social.reddit import RedditSpecialist
from app.agents.marketing.social.lead import SocialLead
from app.agents.marketing.seo.lead import SeoLead
from app.agents.marketing.content.lead import ContentLead
from app.agents.marketing.content.longform import LongformWriter
from app.agents.marketing.content.copywriter import Copywriter
from app.agents.marketing.seo.technical import TechnicalSeoSpecialist
from app.agents.marketing.seo.keyword import KeywordSeoSpecialist
from app.agents.marketing.seo.geo import GeoSpecialist
from app.agents.marketing.creative_designer import CreativeDesigner
from app.agents.marketing.presentation_specialist import PresentationSpecialist
from app.agents.sales.director import SalesDirector
from app.agents.sales.sdr import SalesDevelopmentRep
from app.agents.sales.outreach_specialist import OutreachSpecialist
from app.agents.sales.account_executive import AccountExecutive
from app.agents.sales.sales_analyst import SalesAnalyst
from app.agents.hr.director import HRDirector
from app.agents.hr.specialists import (
    TalentSourcer,
    ScreeningSpecialist,
    InterviewSpecialist,
    PeopleOpsSpecialist,
    OnboardingSpecialist,
)
from app.core.logger import get_logger

log = get_logger(__name__)

# role (as stored in department_employees.role) -> agent class
#
# Coding / engineering / security / data / video agents are NOT special classes.
# They are the generic EmployeeAgent - their specialty comes from the generated
# persona, and they get the shared run_command/write_file/read_file execution
# tools automatically via EmployeeAgent._has_capability("shell"). So there is no
# per-domain class to register: one prompt = one specialist, for any field.
_REGISTRY: dict[str, type[EmployeeAgent]] = {
    "marketing_director": MarketingDirector,
    "research_analyst": ResearchAnalyst,
    "campaign_manager": CampaignManager,
    "meta_ads_manager": MetaAdsManager,
    "google_ads_manager": GoogleAdsManager,
    "seo_specialist": SeoSpecialist,
    "demand_gen_specialist": DemandGenSpecialist,
    "marketing_analyst": MarketingAnalyst,
    "content_writer": ContentWriter,
    "brand_voice_specialist": BrandVoiceSpecialist,
    "brand_strategist": BrandStrategist,
    "email_marketing_manager": EmailMarketingManager,
    "account_manager": AccountManager,
    "social_media_manager": SocialMediaManager,
    "social_lead": SocialLead,
    "seo_lead": SeoLead,
    "content_lead": ContentLead,
    "longform_writer": LongformWriter,
    "copywriter": Copywriter,
    "technical_seo_specialist": TechnicalSeoSpecialist,
    "keyword_seo_specialist": KeywordSeoSpecialist,
    "geo_specialist": GeoSpecialist,
    "linkedin_specialist": LinkedInSpecialist,
    "twitter_specialist": TwitterSpecialist,
    "instagram_specialist": InstagramSpecialist,
    "reddit_specialist": RedditSpecialist,
    "creative_designer": CreativeDesigner,
    "presentation_specialist": PresentationSpecialist,
    "sales_director": SalesDirector,
    "sales_development_rep": SalesDevelopmentRep,
    "sdr": SalesDevelopmentRep,  # legacy slug from the original seed (049 normalises it)
    "outreach_specialist": OutreachSpecialist,
    "account_executive": AccountExecutive,
    "sales_analyst": SalesAnalyst,
    "hr_director": HRDirector,
    "talent_acquisition_specialist": TalentSourcer,
    "screening_specialist": ScreeningSpecialist,
    "interview_specialist": InterviewSpecialist,
    "people_ops_specialist": PeopleOpsSpecialist,
    "onboarding_specialist": OnboardingSpecialist,
}


# Auto-created departments name their own agents, and the LLM does not pick from this
# registry - it invents a sensible-sounding slug ("presentation_designer" for a
# Presentation Design team). An exact-match lookup then misses, the agent quietly falls
# back to the generic EmployeeAgent, and it loses the very thing that made it a
# specialist: the real Presentation Specialist guarantees rendered slide images, so
# without it the user gets a deck with no slides in it. Match the JOB when the slug
# doesn't match, in first-hit order.
_ROLE_ALIASES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("presentation", "slide", "deck", "pitch"), "presentation_specialist"),
    (("creative", "graphic", "visual", "illustrat", "artist"), "creative_designer"),
)


def _resolve_role(role: str) -> str:
    if role in _REGISTRY:
        return role
    for keywords, canonical in _ROLE_ALIASES:
        if any(kw in role for kw in keywords):
            return canonical
    return role


def agent_for(company_id: str, node: dict, *, depth: int = 0) -> EmployeeAgent:
    # Hired third-party agents (capabilities include "external") always run
    # through the containment adapter - scoped memory, entitlement gate, no
    # side-effect tools - regardless of what role slug they were hired into.
    caps = node.get("capabilities")
    if isinstance(caps, (list, tuple)) and "external" in caps:
        from app.agents.external_adapter import ExternalAgentAdapter
        return ExternalAgentAdapter(company_id, node, depth=depth)
    role = (node.get("role") or "").lower()
    resolved = _resolve_role(role)
    if resolved != role:
        log.info(f"agent_for: role '{role}' → '{resolved}' (alias)")
    cls = _REGISTRY.get(resolved, EmployeeAgent)
    return cls(company_id, node, depth=depth)
