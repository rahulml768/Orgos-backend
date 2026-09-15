"""Bid changes go through the founder, with every number taken from Google.

The loop this closes: real data → analysis → proposal → APPROVAL → execution → verification.
Two of those links were missing and the gap between them was where fiction could enter.

Proposing bid adjustments (now `plan_work(about='bid_changes')`) asks an LLM for them, and
the LLM was being shown campaign totals - so "current_bid: $2.50" on a keyword was a
plausible number the model had never been given. Applying it needed a separate deliberate
call (now `manage_keywords(action='bid')`), which is good design, but nothing bound the
second step to the first: the founder could approve a
proposal built on invented figures, or nobody had to approve anything at all.

So the plan is reconciled against the account before it is ever shown. Every keyword must
exist, every current bid comes from Google, and every change percentage is computed from
those two real numbers rather than accepted from the model. What cannot be reconciled is
dropped and named, because a proposal is a request to spend differently, and a founder
cannot judge one against figures nobody can source.
"""

from __future__ import annotations

from app.core.logger import get_logger
from app.services.workflow.approval_service import ApprovalService

log = get_logger(__name__)


def _run_async(coro):
    from app.services.analytics.ads_platform_service import _run_async as run
    return run(coro)


def request_bid_changes(
    *,
    company_id: str,
    args: dict,
    department_id: str | None = None,
    created_by: str | None = None,
    role: str = "",
) -> tuple[dict, dict]:
    """Reconcile proposed bids against Google, then queue them for approval."""
    from app.services.analytics.google_ads_api_service import GoogleAdsApiService
    from app.utils.money import parse_money

    campaign = (args.get("campaign_name") or "").strip()
    raw = args.get("changes")
    if not campaign:
        return ({"error": "campaign_name is required"},
                {"type": "error", "tool": "request_bid_changes"})
    if not isinstance(raw, list) or not raw:
        return ({"error": "no changes given - name the keywords and the bids you propose"},
                {"type": "error", "tool": "request_bid_changes"})

    svc = GoogleAdsApiService()
    currency = _run_async(svc.account_currency(company_id))
    if not currency:
        return ({"error": "Could not verify the account currency. Retry before proposing bids."},
                {"type": "error", "tool": "request_bid_changes"})
    live = _run_async(svc.keyword_performance(company_id, campaign_name=campaign, days=30))
    if not live.get("success"):
        return ({"success": False, "error": live.get("error")},
                {"type": "error", "tool": "request_bid_changes"})
    by_text = {str(k.get("keyword") or "").lower(): k for k in (live.get("keywords") or [])}
    if not by_text:
        return ({"success": False,
                 "error": f"'{campaign}' has no keywords to re-bid",
                 "instruction": "Say that plainly rather than proposing bids for keywords "
                                "that do not exist."},
                {"type": "error", "tool": "request_bid_changes"})

    planned, rejected = [], []
    for c in raw:
        if not isinstance(c, dict):
            continue
        text = " ".join(str(c.get("keyword") or "").split()).lower()
        row = by_text.get(text)
        if not row:
            # NOT SILENTLY DROPPED. A keyword the model named that the account has never
            # held is the single clearest sign the proposal was imagined, and hiding it
            # would leave the rest looking trustworthy.
            rejected.append({"keyword": c.get("keyword"),
                             "reason": "not a keyword in this campaign"})
            continue
        new_bid, named_currency = parse_money(c.get("new_bid"))
        if named_currency and named_currency != currency:
            rejected.append({"keyword": row["keyword"], "reason": f"This account uses {currency}, not {named_currency}"})
            continue
        if new_bid is None or new_bid <= 0:
            rejected.append({"keyword": row["keyword"],
                             "reason": f"no usable new bid ({c.get('new_bid')!r})"})
            continue
        current = row.get("bid")
        planned.append({
            "keyword": row["keyword"],
            "match_type": row.get("match_type"),
            # Google's figure, never the model's.
            "current_bid": current,
            "new_bid": round(new_bid, 2),
            "change_pct": (round((new_bid - current) / current * 100, 1)
                           if current else None),
            "reason": (str(c.get("reason") or "").strip() or None),
            "cost": row.get("cost"),
            "conversions": row.get("conversions"),
            "cpa": row.get("cpa"),
            "clicks": row.get("clicks"),
            "quality_score": row.get("quality_score"),
        })

    if not planned:
        return ({"success": False, "error": "none of these keywords could be matched to the "
                                            "account", "rejected": rejected,
                 "instruction": "Do NOT present these as queued. Say which keywords could "
                                "not be found and read the account's keywords - "
                                "account_read(about='keywords') - to see the real "
                                "ones before proposing again."},
                {"type": "error", "tool": "request_bid_changes"})

    up = sum(1 for p in planned if p["current_bid"] and p["new_bid"] > p["current_bid"])
    payload = {
        "currency": currency,
        "platform": "google_ads",
        "campaign_name": campaign,
        "changes": planned,
        "rejected": rejected,
        "days_of_data": live.get("days"),
        "summary": (f"{len(planned)} keyword bid change(s) on '{campaign}' - "
                    f"{up} up, {len(planned) - up} down or unchanged"),
    }

    approval = ApprovalService().request_approval(
        company_id=company_id,
        title=f"Change {len(planned)} keyword bid(s) on {campaign}",
        type="ads_bid_change",
        payload=payload,
        department_id=department_id,
        # High because raising a bid raises real spend immediately and silently: no new
        # campaign appears, no card changes, the same campaign simply costs more per click.
        risk_level="high",
        created_by=created_by,
    )
    if not approval:
        return ({"success": False, "error": "could not create approval request"},
                {"type": "error", "tool": "request_bid_changes"})

    log.info(f"ads_bid_change approval {approval['id']} queued by {created_by or role} "
             f"({len(planned)} keywords on {campaign})")
    result = {
        "currency": currency,
        "success": True, "status": "pending_approval", "approval_id": approval["id"],
        "changes": planned,
        "message": f"{len(planned)} bid change(s) queued - nothing changes until approved.",
        "instruction": ("Show the founder each keyword with its CURRENT bid, the proposed "
                        "bid and what the keyword actually cost and converted - those "
                        "figures are Google's and are the reason to agree or not. Say "
                        "plainly that nothing has changed yet."),
    }
    if rejected:
        result["rejected"] = rejected
        result["instruction"] += (" Also name the keywords that were dropped: they are not "
                                  "in this campaign, so any reasoning that relied on them "
                                  "was mistaken.")
    return (result, {"type": "approval_requested", "approval_id": approval["id"],
                     "title": approval.get("title"), "risk": "high", "agent": role})
