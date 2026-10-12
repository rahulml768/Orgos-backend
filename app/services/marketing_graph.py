"""
Wire Marketing department agent hierarchy after install / migration.

Taylor (director)
├── Parker (campaign_manager)
│   ├── Kai (meta_ads_manager)
│   └── Logan (google_ads_manager)
├── Morgan, Reese, Blake, Skylar
├── Elliot (email_marketing_manager)
├── Avery (account_manager)
└── Quinn (social_media_manager)
"""

from app.repositories.agent_repository import AgentRepository
from app.core.logger import get_logger

log = get_logger(__name__)

_DIRECTOR = "marketing_director"
_CAMPAIGN = "campaign_manager"
_PAID = ("meta_ads_manager", "google_ads_manager")
_DIRECT_REPORTS = (
    "research_analyst",
    "seo_specialist",
    "content_writer",
    "brand_voice_specialist",
    "email_marketing_manager",
    "account_manager",
    "social_media_manager",
)

_FIELDS = {
    "marketing_director": "Marketing strategy & orchestration",
    "campaign_manager": "Cross-channel campaign orchestration",
    "meta_ads_manager": "Meta paid social (Facebook & Instagram)",
    "google_ads_manager": "Google Search, Display & Performance Max",
    "research_analyst": "Market & competitor research",
    "seo_specialist": "SEO & organic search",
    "content_writer": "Content & copywriting",
    "brand_voice_specialist": "Brand voice & messaging",
    "email_marketing_manager": "Email marketing & automation",
    "account_manager": "Key account marketing & retention",
    "social_media_manager": "Organic social (LinkedIn, Instagram, Facebook, X)",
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
                    field=_FIELDS[role],
                    parent_id=cid,
                    tools=_TOOLS.get(role),
                )

    for role in _DIRECT_REPORTS:
        node = by_role.get(role)
        if node:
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
