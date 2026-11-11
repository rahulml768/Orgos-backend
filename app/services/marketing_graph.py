"""
Wire Marketing department agent hierarchy after install / migration.

Taylor (director)
├── Parker (campaign_manager)
│   ├── Kai (meta_ads_manager)
│   └── Logan (google_ads_manager)
├── Morgan (research_analyst)
├── Parker (campaign_manager) - the paid and campaign lead
│   ├── Kai (meta_ads_manager), Logan (google_ads_manager)
│   └── Sage (demand_gen_specialist), Elliot (email_marketing_manager)
├── Cora (content_lead)
│   ├── Wren (longform_writer), Cody (copywriter), Blake (content_writer)
│   └── Skylar (brand voice), Jordan (designer), Morgan (presentation)
├── Sienna (seo_lead)
│   ├── Tess (technical_seo_specialist), Kit (keyword_seo_specialist), Gia (geo_specialist)
│   └── Reese (seo_specialist) - rankings reports, links, local
├── Elliot (email_marketing_manager)
├── Avery (account_manager)
└── Sasha (social_lead)
    ├── Lena (linkedin_specialist), Theo (twitter_specialist)
    ├── Ivy (instagram_specialist), Riley (reddit_specialist)
    └── Quinn (social_media_manager) - Facebook, TikTok, cross-channel
"""

from app.repositories.agent_repository import AgentRepository
from app.core.logger import get_logger

log = get_logger(__name__)

_DIRECTOR = "marketing_director"
_CAMPAIGN = "campaign_manager"
#: Who the campaign manager leads: the ad channels, and the two whose job is the campaign's
#: result - the landing page and the email. (Elliot stays under the director where there is
#: no campaign manager.)
_PAID = ("meta_ads_manager", "google_ads_manager", "demand_gen_specialist",
         "email_marketing_manager")
_SOCIAL_LEAD = "social_lead"
#: Who the social lead leads. Reporting to the director directly when there is no lead, so
#: a workspace that has not been given one is wired as it was.
_SOCIAL = (
    "social_media_manager",
    "linkedin_specialist",
    "twitter_specialist",
    "instagram_specialist",
    "reddit_specialist",
)
_SEO_LEAD = "seo_lead"
_SEO = ("seo_specialist", "technical_seo_specialist", "keyword_seo_specialist",
        "geo_specialist")
_CONTENT_LEAD = "content_lead"
_CONTENT = ("content_writer", "longform_writer", "copywriter", "brand_voice_specialist",
            "creative_designer", "presentation_specialist")
_DIRECT_REPORTS = (
    "research_analyst",
    "email_marketing_manager",
    "account_manager",
)

_FIELDS = {
    "marketing_director": "Marketing strategy & orchestration",
    "campaign_manager": "Cross-channel campaign orchestration",
    "meta_ads_manager": "Meta paid social (Facebook & Instagram)",
    "google_ads_manager": "Google Search, Display & Performance Max",
    "research_analyst": "Market & competitor research",
    "seo_specialist": "SEO - technical, keywords, rankings and links",
    "content_writer": "Content - articles, blog posts and copy",
    "brand_voice_specialist": "Brand voice & messaging",
    "email_marketing_manager": "Email marketing, automation and existing customers",
    "account_manager": "Key account marketing & retention",
    "social_media_manager": "Organic social - LinkedIn, X, Instagram, Facebook and TikTok",
    "social_lead": "Social team lead",
    "seo_lead": "SEO team lead",
    "content_lead": "Content team lead",
    "longform_writer": "Long-form content",
    "copywriter": "Conversion copy",
    "technical_seo_specialist": "Technical SEO",
    "keyword_seo_specialist": "Keyword & content SEO",
    "geo_specialist": "GEO - AI search citations",
    "linkedin_specialist": "Organic social - LinkedIn",
    "twitter_specialist": "Organic social - X",
    "instagram_specialist": "Organic social - Instagram",
    "reddit_specialist": "Community - Reddit",
}

_TOOLS = {
    "marketing_director": ["google_analytics"],
    "campaign_manager": ["google_analytics", "meta_ads", "google_ads", "linkedin_ads", "tiktok_ads"],
    "meta_ads_manager": ["meta_ads"],
    "google_ads_manager": ["google_ads"],
    "research_analyst": ["google_sheets", "hubspot"],
    "seo_specialist": ["google_search_console", "semrush"],
    "content_writer": ["wordpress", "canva"],
    "email_marketing_manager": ["mailchimp", "gmail"],
    "social_media_manager": ["linkedin", "meta_ads", "twitter", "tiktok", "canva"],
    "social_lead": [],
    "seo_lead": [],
    "content_lead": [],
    "longform_writer": ["wordpress"],
    "copywriter": ["gmail", "mailchimp"],
    "technical_seo_specialist": ["google_search_console"],
    "keyword_seo_specialist": ["google_search_console", "semrush"],
    "geo_specialist": [],
    "linkedin_specialist": ["linkedin", "canva"],
    "twitter_specialist": ["twitter", "canva"],
    "instagram_specialist": ["instagram", "canva"],
    "reddit_specialist": ["reddit"],
}


def wire_marketing_hierarchy(department_id: str) -> None:
    """Set parent_id / node_type / field for a Marketing department's agents."""
    repo = AgentRepository()
    nodes = repo.get_by_department(department_id)
    if not nodes:
        return

    by_role = {(n.get("role") or "").lower(): n for n in nodes}
    director = by_role.get(_DIRECTOR)
    if not director:
        log.warning(f"Marketing graph: no marketing_director in dept {department_id}")
        return

    did = director["id"]
    wired = {did}
    repo.set_graph_meta(
        did, node_type="director", field=_FIELDS[_DIRECTOR],
        parent_id=None, tools=_TOOLS.get(_DIRECTOR),
    )

    campaign = by_role.get(_CAMPAIGN)
    if campaign:
        wired.add(campaign["id"])
        repo.set_graph_meta(
            campaign["id"],
            node_type="manager",
            field=_FIELDS[_CAMPAIGN],
            parent_id=did,
        )
        cid = campaign["id"]
        for role in _PAID:
            node = by_role.get(role)
            if node:
                wired.add(node["id"])
                repo.set_graph_meta(
                    node["id"],
                    node_type="specialist",
                    field=_FIELDS.get(role) or role.replace("_", " ").title(),
                    parent_id=cid,
                    tools=_TOOLS.get(role),
                )

    # The social team hangs from its lead, the lead from the director. With no lead
    # installed they report to the director, as before.
    social_parent = did
    lead = by_role.get(_SOCIAL_LEAD)
    if lead:
        wired.add(lead["id"])
        repo.set_graph_meta(lead["id"], node_type="manager", field=_FIELDS[_SOCIAL_LEAD],
                            parent_id=did, tools=_TOOLS.get(_SOCIAL_LEAD))
        social_parent = lead["id"]
    for role in _SOCIAL:
        node = by_role.get(role)
        if node:
            wired.add(node["id"])
            repo.set_graph_meta(node["id"], node_type="specialist", field=_FIELDS[role],
                                parent_id=social_parent, tools=_TOOLS.get(role))

    # The same shape for SEO: a lead over the specialists, or the director over them when
    # no lead is installed.
    seo_parent = did
    seo_lead = by_role.get(_SEO_LEAD)
    if seo_lead:
        wired.add(seo_lead["id"])
        repo.set_graph_meta(seo_lead["id"], node_type="manager", field=_FIELDS[_SEO_LEAD],
                            parent_id=did, tools=_TOOLS.get(_SEO_LEAD))
        seo_parent = seo_lead["id"]
    for role in _SEO:
        node = by_role.get(role)
        if node:
            wired.add(node["id"])
            repo.set_graph_meta(node["id"], node_type="specialist", field=_FIELDS[role],
                                parent_id=seo_parent, tools=_TOOLS.get(role))

    # And for content: a lead over the writers, the voice, the designer and the deck-maker.
    content_parent = did
    content_lead = by_role.get(_CONTENT_LEAD)
    if content_lead:
        wired.add(content_lead["id"])
        repo.set_graph_meta(content_lead["id"], node_type="manager",
                            field=_FIELDS[_CONTENT_LEAD], parent_id=did,
                            tools=_TOOLS.get(_CONTENT_LEAD))
        content_parent = content_lead["id"]
    for role in _CONTENT:
        node = by_role.get(role)
        if node:
            wired.add(node["id"])
            # The designer and the deck-maker have no entry in _FIELDS: they were always
            # titled from their role, and keep being.
            repo.set_graph_meta(node["id"], node_type="specialist",
                                field=_FIELDS.get(role) or role.replace("_", " ").title(),
                                parent_id=content_parent, tools=_TOOLS.get(role))

    for role in _DIRECT_REPORTS:
        node = by_role.get(role)
        if node and node["id"] not in wired:       # already placed under its lead
            wired.add(node["id"])
            repo.set_graph_meta(
                node["id"],
                node_type="specialist",
                field=_FIELDS[role],
                parent_id=did,
                tools=_TOOLS.get(role),
            )

    # The catalog can add specialists without extending the original role map.
    # Give unlinked AI staff their department director while preserving configured
    # reporting lines and human/director nodes.
    for node in nodes:
        if (node["id"] in wired or node.get("parent_id") or node.get("is_human")
                or node.get("node_type") in ("human", "director")):
            continue
        role = str(node.get("role") or "").lower()
        repo.set_graph_meta(node["id"],
            node_type=node.get("node_type") or "specialist",
            field=node.get("field") or _FIELDS.get(role) or role.replace("_", " ").title(),
            parent_id=did, tools=_TOOLS.get(role))

    log.info(f"Marketing agent graph wired for department {department_id}")
