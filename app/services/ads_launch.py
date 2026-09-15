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

import re
import math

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
    from app.core.money import money
    from app.utils.money import budget_period, parse_money

    platform = (args.get("platform") or "").strip().lower()
    objective = (args.get("objective") or "").strip()
    budget, written_in = parse_money(args.get("budget"))
    if not platform or not objective or budget is None or budget <= 0:
        return ({"error": "platform, objective and budget are required "
                          "(budget like 1500 a day)"},
                {"type": "error", "tool": "launch_ads_campaign"})
    if platform not in PLATFORMS:
        return ({"error": f"unknown platform {platform!r} - one of {', '.join(PLATFORMS)}"},
                {"type": "error", "tool": "launch_ads_campaign"})

    # THE MONEY IS IN THE ACCOUNT'S CURRENCY, PER THE PERIOD THE FOUNDER SAID. Every figure
    # here used to be labelled USD and a large one silently became a monthly total - on an
    # account that bills in rupees, "₹2,000 a day" was refused and "2000" became ₹66 a day.
    stated_currency = str(args.get("budget_currency") or "").strip().upper()
    if written_in and stated_currency and written_in != stated_currency:
        return ({"error": "The written budget and budget_currency disagree. Restate them consistently."},
                {"type": "error", "tool": "launch_ads_campaign"})

    guardrails = args.get("guardrails") or {}
    allowed_rails = {"max_daily_spend", "max_cpa", "min_roas", "max_spend_no_conv"}
    if (not isinstance(guardrails, dict) or set(guardrails) - allowed_rails
            or any(isinstance(v, bool) or not isinstance(v, (int, float))
                   or not math.isfinite(v) or v <= 0 for v in guardrails.values())):
        return ({"error": "Guardrails must be positive finite numeric limits in the account currency (ROAS is a ratio)."},
                {"type": "error", "tool": "launch_ads_campaign"})
    currency = written_in or stated_currency or ("USD" if platform != "google_ads" else "")
    if platform == "google_ads":
        try:
            from app.services.analytics.ads_platform_service import _run_async
            from app.services.analytics.google_ads_api_service import GoogleAdsApiService
            billed = _run_async(GoogleAdsApiService().account_currency(company_id)) or ""
        except Exception as e:
            log.debug(f"account currency unavailable: {e}")
            billed = ""
        if not billed:
            return ({"error": "Could not verify the Google Ads account currency. Retry the account read before queueing."},
                    {"type": "error", "tool": "launch_ads_campaign"})
        if currency and currency != billed:
            return ({"error": f"the budget is written in {currency} but this Google Ads "
                              f"account bills in {billed}",
                     "instruction": f"Nothing was queued. Ask the founder for the budget in "
                                    f"{billed} - never convert it yourself."},
                    {"type": "error", "tool": "launch_ads_campaign"})
        currency = billed
    period = (str(args.get("budget_period") or "").strip().lower()
              or budget_period(args.get("budget")) or ("daily" if platform != "google_ads" else ""))
    if period not in ("daily", "monthly"):
        return ({"error": "Is this budget daily or monthly? Use the founder's stated period."},
                {"type": "needs_clarification", "question": "Is that budget per day or per month?"})
    written_period = budget_period(args.get("budget"))
    if written_period and written_period != period:
        return ({"error": "The written budget and budget_period disagree."},
                {"type": "error", "tool": "launch_ads_campaign"})

    # WHAT THE FOUNDER IS ACTUALLY APPROVING has to be ON the card, not implied by it.
    #
    # `locations` is the one that mattered: it used to travel only as free-text `targeting`
    # and was then dropped before the campaign was built, so a card saying "target India"
    # produced a campaign that served worldwide. Carried as a real list, it reaches the
    # create call, becomes location criteria, and - just as importantly - can be read back
    # off the approval so the founder sees WHERE their money goes before they say yes.
    #
    # The rest are here for the same reason: an approval that does not state the campaign
    # type, the language or what counts as a conversion is asking somebody to agree to
    # something they cannot see.
    places = args.get("locations")
    if not places and (args.get("targeting") or "").strip():
        places = [p.strip() for p in re.split(r"[,;/]| and ", args["targeting"]) if p.strip()]

    payload = {
        "platform": platform,
        "campaign_type": (args.get("campaign_type") or "search").lower(),
        "campaign_name": args.get("campaign_name") or objective,
        "objective": objective,
        "audience": args.get("audience"),
        "budget": budget,
        "budget_currency": currency or None,
        "budget_period": period,
        # Free text kept beside the resolved list: the founder's own wording is what the
        # card should read back to them, and the list is what gets executed.
        "targeting": args.get("targeting"),
        "locations": places or None,
        "language": (args.get("language") or "en"),
        "creative_angle": args.get("creative_angle"),
        "landing_url": args.get("landing_url") or args.get("final_url") or company_website,
        "keywords": args.get("keywords"),
        "negative_keywords": args.get("negative_keywords"),
        "headlines": args.get("headlines"),
        "descriptions": args.get("descriptions"),
        # HOW IT BIDS is part of what is being approved: the same budget spent on manual
        # CPC and on Maximize Conversions buys different things, and only one of them
        # depends on the account counting anything.
        "bidding_strategy": (args.get("bidding_strategy") or "manual_cpc").lower(),
        "target_cpa": args.get("target_cpa"),
        # PMax needs two things Search does not, and an approval that omits them produces
        # a card the founder can approve into a refusal.
        "long_headline": args.get("long_headline"),
        "business_name": args.get("business_name"),
        "conversion_goal": args.get("conversion_goal"),
        # The campaign beyond one ad: themed ad groups, the extra lines under the ad, a form
        # that collects the lead on Google, and pictures taken from the company's own site.
        "ad_groups": args.get("ad_groups") if isinstance(args.get("ad_groups"), list) else None,
        "sitelinks": args.get("sitelinks") if isinstance(args.get("sitelinks"), list) else None,
        "callouts": args.get("callouts") if isinstance(args.get("callouts"), list) else None,
        "lead_form": args.get("lead_form") if isinstance(args.get("lead_form"), dict) else None,
        "site_images": args.get("site_images") if isinstance(args.get("site_images"), dict) else None,
        "requested_by": created_by,
        "guardrails": guardrails,
        "department_id": department_id,
    }
    from app.services.analytics.google_ads_api_service import GoogleAdsApiService
    daily = GoogleAdsApiService.daily_amount(budget, period)

    # PREFLIGHT BEFORE THE CARD, not as advice about calling it.
    #
    # The tool description asks the agent to check first, and an instruction is something a
    # model can skip - the same lesson the routing fix cost a day to learn. So the check
    # runs here, where the approval is actually made, and a campaign that cannot be created
    # never becomes a card.
    #
    # Errors only. Warnings ride along ON the approval instead of blocking it: "no
    # conversion tracking" or "this runs worldwide" are things the founder should decide
    # WITH, not things that should stop them deciding at all.
    checks = {}
    if platform == "google_ads":
        try:
            from app.services.analytics.ads_platform_service import _run_async
            from app.services.analytics.google_ads_api_service import GoogleAdsApiService

            checks = _run_async(GoogleAdsApiService().preflight(
                company_id,
                name=payload["campaign_name"], daily_budget=daily,
                final_url=payload["landing_url"] or "",
                locations=payload["locations"], targeting=payload["targeting"] or "",
                headlines=payload["headlines"], descriptions=payload["descriptions"],
                keywords=payload["keywords"],
                bidding_strategy=payload["bidding_strategy"],
                campaign_type=payload.get("campaign_type") or "search",
                long_headline=payload.get("long_headline") or "",
                business_name=payload.get("business_name") or "",
                ad_groups=payload["ad_groups"], sitelinks=payload["sitelinks"],
                callouts=payload["callouts"], lead_form=payload["lead_form"],
                site_images=payload["site_images"], budget_currency=currency,
                language=payload["language"], target_cpa=payload["target_cpa"])) or {}
        except Exception as e:
            # A failed check must not become a silent pass - say it could not be run.
            log.warning(f"preflight could not run: {e}")
            checks = {"ready": False, "errors": ["Pre-launch checks could not run. Retry before approval."],
                      "warnings": []}

        if checks.get("errors"):
            log.info(f"ads preflight blocked the launch: {checks['errors']}")
            return ({"success": False, "blocked_by_preflight": True,
                     "errors": checks["errors"], "warnings": checks.get("warnings") or [],
                     "instruction": "Do NOT tell the founder a campaign was queued - nothing "
                                    "was. List what has to be fixed first, in their words, "
                                    "and offer to fix what you can yourself."},
                    {"type": "needs_clarification",
                     "question": "That campaign can't be created yet: "
                                 + "; ".join(checks["errors"][:3])})
        if checks.get("warnings"):
            payload["preflight_warnings"] = checks["warnings"]

    per = "day" if period == "daily" else "month"
    shown = f"{money(budget, currency, decimals=0)}/{per}"
    approval = ApprovalService().request_approval(
        company_id=company_id,
        title=f"Launch {platform} ads: {objective} ({shown})",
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
             f"({platform}, {shown})")
    return (
        {"success": True, "status": "pending_approval", "approval_id": approval["id"],
         "message": f"Campaign queued - needs human approval before it spends "
                    f"{shown} on {platform}."},
        {"type": "approval_requested", "approval_id": approval["id"],
         "title": approval.get("title"), "risk": "high", "agent": role},
    )
