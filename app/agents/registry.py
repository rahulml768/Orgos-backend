"""
Agent registry — maps a node's role to its agent class.

Resolution is dynamic: a role with a specialised class (e.g. marketing_director
-> MarketingDirector) uses it; everything else falls back to the generic
EmployeeAgent. New department agents register here as we build them out, one by
one. No agent personas are hardcoded — only the *capabilities* differ by class.
"""

from app.agents.base import EmployeeAgent
from app.agents.engineering.developer import DeveloperAgent
from app.agents.marketing.director import MarketingDirector
from app.agents.marketing.research_analyst import ResearchAnalyst
from app.agents.marketing.campaign_manager import CampaignManager
from app.agents.marketing.meta_ads_manager import MetaAdsManager
from app.agents.marketing.google_ads_manager import GoogleAdsManager
from app.agents.marketing.seo_specialist import SeoSpecialist
from app.agents.marketing.content_writer import ContentWriter
from app.agents.marketing.brand_voice_specialist import BrandVoiceSpecialist
from app.agents.marketing.email_marketing_manager import EmailMarketingManager
from app.agents.marketing.account_manager import AccountManager
from app.agents.marketing.social_media_manager import SocialMediaManager
from app.agents.marketing.creative_designer import CreativeDesigner

# role (as stored in department_employees.role) -> agent class
_REGISTRY: dict[str, type[EmployeeAgent]] = {
    # Engineering / coding
    "developer": DeveloperAgent,
    "software_developer": DeveloperAgent,
    "python_developer": DeveloperAgent,
    "engineer": DeveloperAgent,
    "software_engineer": DeveloperAgent,
    "backend_developer": DeveloperAgent,
    "full_stack_developer": DeveloperAgent,
    "data_engineer": DeveloperAgent,
    # Marketing
    "marketing_director": MarketingDirector,
    "research_analyst": ResearchAnalyst,
    "campaign_manager": CampaignManager,
    "meta_ads_manager": MetaAdsManager,
    "google_ads_manager": GoogleAdsManager,
    "seo_specialist": SeoSpecialist,
    "content_writer": ContentWriter,
    "brand_voice_specialist": BrandVoiceSpecialist,
    "email_marketing_manager": EmailMarketingManager,
    "account_manager": AccountManager,
    "social_media_manager": SocialMediaManager,
    "creative_designer": CreativeDesigner,
}


def agent_for(company_id: str, node: dict, *, depth: int = 0) -> EmployeeAgent:
    cls = _REGISTRY.get((node.get("role") or "").lower(), EmployeeAgent)
    return cls(company_id, node, depth=depth)
