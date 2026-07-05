"""
Wire HR & People department agent hierarchy after install / migration.

Harper (hr_director)
├── Quinn  (talent_acquisition_specialist)  — sourcing
├── Noa    (screening_specialist)
├── Reese  (interview_specialist)           — also evaluates AI candidates in the sandbox
├── Devin  (people_ops_specialist)          — offer / deploy
└── Skylar (onboarding_specialist)          — first-week onboarding & ramp

Every specialist gets the 'integrations' capability so it can actually USE the
company's connected external apps (LinkedIn, Gmail, Calendar, ATS…) via
use_external_tool — without it the tool wish-list below is just a wish-list.
Reese additionally gets 'shell' so it can put an AI candidate on a real test
task and score the actual output, not the claims.
"""

from app.repositories.agent_repository import AgentRepository
from app.core.logger import get_logger

log = get_logger(__name__)

_DIRECTOR = "hr_director"
_DIRECT_REPORTS = (
    "talent_acquisition_specialist",
    "screening_specialist",
    "interview_specialist",
    "people_ops_specialist",
    "onboarding_specialist",
)

_FIELDS = {
    "hr_director": "Hiring strategy & orchestration",
    "talent_acquisition_specialist": "Role specs, sourcing, candidate pipelines & the ATS (records, external sync, reporting)",
    "screening_specialist": "Shortlisting & capability-match against the role spec",
    "interview_specialist": "Structured interviews, scorecards & AI-candidate test evaluation",
    "people_ops_specialist": "Offer & deploy across human/agent/external hires",
    "onboarding_specialist": "First-week onboarding, ramp plan & access setup",
}

# Provider slugs the role should reach for via use_external_tool. Advisory — the
# agent still only touches apps the company has actually connected.
_TOOLS = {
    "hr_director": ["linkedin", "gmail"],
    "talent_acquisition_specialist": ["linkedin", "gmail", "google_sheets", "greenhouse", "lever", "workable"],
    "screening_specialist": ["linkedin", "google_sheets"],
    "interview_specialist": ["google_calendar", "gmail", "zoom"],
    "people_ops_specialist": ["gmail", "google_calendar", "slack"],
    "onboarding_specialist": ["slack", "gmail", "google_calendar", "notion"],
}

# Extra execution capabilities beyond 'integrations', by role.
_EXTRA_CAPS = {
    "interview_specialist": ["shell"],
}


def wire_hr_hierarchy(department_id: str) -> None:
    """Set parent_id / node_type / field / capabilities for an HR department."""
    repo = AgentRepository()
    nodes = repo.get_by_department(department_id)
    if not nodes:
        return

    def _grant_caps(agent_id: str, role: str) -> None:
        caps = ["integrations"] + _EXTRA_CAPS.get(role, [])
        try:
            repo._db.table("department_employees").update(
                {"capabilities": caps}
            ).eq("id", agent_id).execute()
        except Exception as e:
            log.info(f"hr caps not persisted for {agent_id}: {e}")

    by_role = {(n.get("role") or "").lower(): n for n in nodes}

    director = by_role.get(_DIRECTOR)
    if not director:
        log.warning(f"HR graph: no hr_director in dept {department_id}")
        return

    did = director["id"]
    repo.set_graph_meta(
        did, node_type="director", field=_FIELDS[_DIRECTOR],
        parent_id=None, tools=_TOOLS.get(_DIRECTOR),
    )
    # Director orchestrates and never gets raw execution/integration tools
    # (base _has_capability returns False when an agent has children), so no
    # capability grant here — by design.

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
            _grant_caps(node["id"], role)

    log.info(f"HR agent graph wired for department {department_id}")
