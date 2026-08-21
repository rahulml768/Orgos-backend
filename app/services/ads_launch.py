"""Queue a paid campaign for human approval - the one implementation, for every caller.

WHO CAN LAUNCH WAS THE BUG. `launch_ads_campaign` lived only on MarketingDirector, so the
whole feature dead-ended the moment Alex did the sensible thing and delegated straight to
the channel specialist. Logan would research the account, build the campaign structure,
write the keyword plan and draft the RSA - and then stop, because the one tool that turns a
plan into an approval was not in his hands. Measured live: a request naming budget, landing
page, geo and objective produced six deliverables and zero approvals, and nothing in the
product said why.

It reads as "the agent didn't do it" and it is really "the agent couldn't".

So the capability moved to where the plan already is, and the implementation moved here so
that moving it did not mean writing it twice. The human gate is untouched: this creates a
high-risk approval row, it does not spend. Approving is still the only thing that reaches
Google, and the campaign is still created PAUSED when it does.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.services.workflow.approval_service import ApprovalService

log = get_logger(__name__)

#: Platforms a campaign can be queued for. Anything else is refused rather than queued
#: against a platform nothing knows how to execute.
PLATFORMS = ("meta_ads", "google_ads", "linkedin_ads", "tiktok_ads")


def launch_ads_campaign(
    *,
    company_id: str,
    args: dict,
    department_id: str | None = None,
    created_by: str | None = None,
    role: str = "",
    company_website: str | None = None,
) -> tuple[dict, dict]:
    """Create the approval. Returns (result, action) in the agents' tool-return shape."""
    from app.utils.money import parse_usd

    platform = (args.get("platform") or "").strip().lower()
    objective = (args.get("objective") or "").strip()
    budget = parse_usd(args.get("budget"))
    if not platform or not objective or budget is None:
        return ({"error": "platform, objective and budget are required "
                          "(budget like 500 or $500)"},
                {"type": "error", "tool": "launch_ads_campaign"})
    if platform not in PLATFORMS:
        return ({"error": f"unknown platform {platform!r} - one of {', '.join(PLATFORMS)}"},
                {"type": "error", "tool": "launch_ads_campaign"})

    payload = {
        "platform": platform,
        "objective": objective,
        "audience": args.get("audience"),
        "budget": budget,
        "budget_currency": "USD",
        "targeting": args.get("targeting"),
        "creative_angle": args.get("creative_angle"),
        "landing_url": args.get("landing_url") or args.get("final_url") or company_website,
        "keywords": args.get("keywords"),
        "headlines": args.get("headlines"),
        "descriptions": args.get("descriptions"),
        "requested_by": created_by,
    }

    approval = ApprovalService().request_approval(
        company_id=company_id,
        title=f"Launch {platform} ads: {objective} (${budget:g})",
        type="ads_campaign",
        payload=payload,
        department_id=department_id,
        risk_level="high",
        created_by=created_by,
    )
    if not approval:
        return ({"success": False, "error": "could not create approval request"},
                {"type": "error", "tool": "launch_ads_campaign"})

    log.info(f"ads_campaign approval {approval['id']} queued by {created_by or role} "
             f"({platform}, ${budget:g})")
    return (
        {"success": True, "status": "pending_approval", "approval_id": approval["id"],
         "message": f"Campaign queued - needs human approval before it spends "
                    f"${budget:g} on {platform}."},
        {"type": "approval_requested", "approval_id": approval["id"],
         "title": approval.get("title"), "risk": "high", "agent": role},
    )
