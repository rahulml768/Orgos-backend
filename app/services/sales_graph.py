"""
Wire Sales department agent hierarchy after install / migration.

Dana (sales_director)
├── Jordan (sales_development_rep)
├── Casey (outreach_specialist)
├── Morgan (account_executive)
└── Sam (sales_analyst)
"""

from app.repositories.agent_repository import AgentRepository
from app.core.logger import get_logger

log = get_logger(__name__)

_DIRECTOR = "sales_director"
_DIRECT_REPORTS = (
    "sales_development_rep",
    "outreach_specialist",
    "account_executive",
    "sales_analyst",
)

_FIELDS = {
    "sales_director": "Revenue strategy & orchestration",
    "sales_development_rep": "Ideal customer profiles (ICP), prospecting, lead lists, research & qualification",
    "outreach_specialist": "Cold outreach & follow-up cadences",
    "account_executive": "Deals: discovery, demos, proposals, closing",
    "sales_analyst": "Pipeline analytics & forecasting",
}

_TOOLS = {
    "sales_director": ["hubspot", "salesforce"],
    "sales_development_rep": ["apollo", "linkedin", "hubspot", "google_sheets"],
    "outreach_specialist": ["gmail", "linkedin", "hubspot"],
    "account_executive": ["hubspot", "salesforce", "gmail", "zoom"],
    "sales_analyst": ["hubspot", "salesforce", "google_sheets"],
}


def wire_sales_hierarchy(department_id: str) -> None:
    """Set parent_id / node_type / field for a Sales department's agents."""
    repo = AgentRepository()
    nodes = repo.get_by_department(department_id)
    if not nodes:
        return

    # Every sales agent gets the 'integrations' capability so it can actually USE
    # the user's connected external apps (Apollo, HubSpot, Gmail, LinkedIn, Zoom,
    # Sheets…) via use_external_tool — without this the roster above is just a
    # wish-list the agents can't touch.
    def _grant_integrations(agent_id: str) -> None:
        try:
            repo._db.table("department_employees").update(
                {"capabilities": ["integrations"]}
            ).eq("id", agent_id).execute()
        except Exception as e:
            log.info(f"sales caps not persisted for {agent_id}: {e}")

    by_role = {(n.get("role") or "").lower(): n for n in nodes}
    # Legacy slug — 049 normalises it, but wire correctly even pre-migration.
    if "sdr" in by_role and "sales_development_rep" not in by_role:
        by_role["sales_development_rep"] = by_role["sdr"]

    director = by_role.get(_DIRECTOR)
    if not director:
        log.warning(f"Sales graph: no sales_director in dept {department_id}")
        return

    did = director["id"]
    repo.set_graph_meta(
        did, node_type="director", field=_FIELDS[_DIRECTOR],
        parent_id=None, tools=_TOOLS.get(_DIRECTOR),
    )
    _grant_integrations(did)

    for role in _DIRECT_REPORTS:
        node = by_role.get(role)
        if node:
            repo.set_graph_meta(
                node["id"],
                node_type="specialist",
                field=_FIELDS[role],
                parent_id=did,
                tools=_TOOLS.get(role),
            )
            _grant_integrations(node["id"])

    log.info(f"Sales agent graph wired for department {department_id}")
